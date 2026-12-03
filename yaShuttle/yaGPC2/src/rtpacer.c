/* See rtpacer.h. */
#include "rtpacer.h"

#include "compat.h"
#include "cpu.h"

#include "envcache.h"
#include <stdio.h>
#include <stdlib.h>

/* The most simulated time one rtpacer_advance_idle step will carry the
 * wait state forward by.
 *
 * The wait state is paced by converting elapsed wall time into simulated
 * time, so whatever the host was doing instead of calling us comes back
 * as a lump advanced in a single call, with nothing servicing sockets
 * inside it.  A receive time out is measured in the simulated time that
 * lump just burned: an 85 ms refresh at factor 0.35 would land 30 ms of
 * simulated time at once, past the 20 ms floor a bus receive gets, so a
 * reply already at the socket would arrive to a transaction that had
 * been error-terminated.  Capping the lump is what keeps the two clocks
 * inside each other's tolerance.
 *
 * The cap no longer DROPS the remainder (it did, and that was one of the
 * ways the simulated clock lost time permanently): what is left over is
 * still owed and the next pass still sees it.  So the cap now only decides
 * how finely a deficit is repaid, and it stays well inside a bus receive
 * timeout -- the wait loop skips its sleep while behind, so successive
 * passes come back-to-back and 5 ms apiece is repaid quickly. */
#define IDLE_CATCHUP_MAX_NS 5000000.0   /* 5 ms of simulated time per pass */

/* AND THE DEADLINE IT HAS TO STAY INSIDE IS NOT THE BUS TIMEOUT.  The cap
 * above was sized against a bus receive timeout, which on a display bus is
 * 5.0 ms -- but the tightest deadline the flight software measures in
 * SIMULATED time is FCOS's sync timeout, 3.85 ms, and 5 ms is longer than
 * that.  A single repayment pass can therefore carry a waiting computer's
 * clock past the point where its peers' sync codes are "late" even though
 * no wall time has passed for them, and the machine fails all three at once
 * from FCMISYNC -- which is the signature recorded in ledger #190.
 *
 * YAGPC_IDLE_CATCHUP_MS sets it, so the hypothesis is one run rather than
 * one rebuild, and YAGPC_IDLE_CATCHUP_TRACE reports any pass that repays
 * more than a millisecond, which is rare enough to leave on. */
/* SET WHEN THERE ARE PEERS TO STAY IN STEP WITH.  The 5 ms default exists to
 * keep a catch-up lump inside a bus receive time-out, which is a one-machine
 * concern.  With a vehicle barrier running, the governing number is much
 * smaller: the barrier is checked BETWEEN passes and never inside one, so a
 * single pass is exactly how far a machine can overshoot its peers, and the
 * flight software holds a sync code for only 103-188 us (FCMCTT3, FCMST3,
 * FCMIT3).  Measured on a five-computer ascent, dropping the cap from 5 ms to
 * 50 us cut the excursions past that window from 12,664 to 7,917 in 700
 * million samples and the fail votes from 11 to 4 (#227). */
static double idleCapOverrideNs = 0.0;

void rtpacer_set_idle_cap_ns(double ns) {
    if (ns > 0.0) idleCapOverrideNs = ns;
}

static double idle_catchup_max_ns(void) {
    static int init = 0;
    static double ns = IDLE_CATCHUP_MAX_NS;
    if (!init) {
        init = 1;
        const char *e = yagpc_getenv("YAGPC_IDLE_CATCHUP_MS");
        if (e != NULL) {
            char *end = NULL;
            double v = strtod(e, &end);
            if (end != NULL && *end == '\0' && v > 0.0) ns = v * 1e6;
        }
    }
    /* The environment still wins, so a measurement can override either. */
    if (idleCapOverrideNs > 0.0 && yagpc_getenv("YAGPC_IDLE_CATCHUP_MS") == NULL)
        return idleCapOverrideNs;
    return ns;
}

/* WHEN A REBASE IS LEGITIMATE.
 *
 * Re-basing says: the machine was STOPPED, the world moved on, carry on
 * from here.  It is right for a host stall that has nothing to do with
 * the simulated machine -- a debugger breakpoint, a long single-step --
 * because repaying that as simulated time is actively harmful when a real
 * peripheral is on the other end of a UDP socket.  Datagrams the
 * peripheral sent while we were stopped are already gone (UDP has no
 * retransmission, and a receive buffer that fills drops what arrives
 * next), so the reply those milliseconds were owed to no longer exists.
 * Racing the simulated clock forward through them only runs every
 * outstanding transaction past its receive time out.
 *
 * rtpacer_resync() is the only caller that describes that situation.
 *
 * It is NOT right for merely running behind, and it used to be applied
 * there too -- on every wake from a wait state, on any deficit past 250 ms
 * while executing, and on a slow peer.  Those write-offs were the whole of
 * a measured 21% loss: 2858 rebases discarding 40.6 s of a 183 s run, on a
 * host using 15% of one core.  Behind is not stopped; behind is repaid. */

void rtpacer_init(RTPacer *p, struct CPU *cpu, double factor, double idleTimeoutMs) {
    p->cpu = cpu;
    p->factor = factor;
    p->rateCheckSeconds = 0.0;
    p->idleTimeoutMs = idleTimeoutMs;
    p->minSleepMs = 2.0;
    p->idlePollSeconds = RTPACE_IDLE_POLL_SECONDS;
    p->wallStartSeconds = yagpc_monotonic_seconds();
    p->simStartUs = cpu->elapsedTimeUs;
    p->wallBirthSeconds = p->wallStartSeconds;
    p->idleStartWallSeconds = p->wallStartSeconds;
    p->idleStartSimUs = p->simStartUs;
    p->statLastReportSeconds = p->wallStartSeconds;
    p->statIdleWallSeconds = 0.0;
    p->statSleepSeconds = 0.0;
    p->statIdleCalls = 0;
    p->statCappedCalls = 0;
    p->statCappedLostMs = 0.0;
    p->statRebaseCalls = 0;
    p->statRebaseLostMs = 0.0;
    for (int i = 0; i < 4; i++) { p->statRebaseWhyCalls[i] = 0; p->statRebaseWhyMs[i] = 0.0; }
    p->statIdleLoopWallS = 0.0;
    p->statIdleLoopSimS = 0.0;
    p->statFlushWallS = 0.0;
    p->statFlushCalls = 0;
    p->statExecWallS = 0.0;
    p->statExecCalls = 0;
    p->statHoldWallS = 0.0;
    p->statHoldCalls = 0;
    p->statHoldGot = 0;
}

/* Every couple of seconds, say how the wall clock was spent and what
 * fraction of real time the simulation actually achieved. */
static void rtpacer_report(RTPacer *p) {
    static int on = -1;
    if (on < 0) on = yagpc_getenv("YAGPC_PACETRACE") != NULL;
    if (!on) return;
    double now = yagpc_monotonic_seconds();
    if (now - p->statLastReportSeconds < 2.0) return;
    double wall = now - p->wallBirthSeconds;
    double sim = (p->cpu->elapsedTimeUs - 0.0) / 1e6;
    fprintf(stderr,
            "PACE gpc=%d wall=%8.2fs sim=%8.2fs rate=%.3f | idle: %ld calls %.2fs wall, "
            "capped %ld (%.0f ms sim dropped) | slept %.2fs | rebase %ld (%.1fs written off)\n",
            p->gpcId, wall, sim, wall > 0 ? sim / wall : 0.0, p->statIdleCalls,
            p->statIdleWallSeconds, p->statCappedCalls, p->statCappedLostMs,
            p->statSleepSeconds, p->statRebaseCalls, p->statRebaseLostMs / 1000.0);
    fprintf(stderr,
            "  gpc=%d rebase by cause: pace %ld/%.1fs  wake %ld/%.1fs  peer %ld/%.1fs  resync %ld/%.1fs\n",
            p->gpcId, p->statRebaseWhyCalls[0], p->statRebaseWhyMs[0] / 1000.0,
            p->statRebaseWhyCalls[1], p->statRebaseWhyMs[1] / 1000.0,
            p->statRebaseWhyCalls[2], p->statRebaseWhyMs[2] / 1000.0,
            p->statRebaseWhyCalls[3], p->statRebaseWhyMs[3] / 1000.0);
    fprintf(stderr, "  gpc=%d exec1: %ld calls %.2fs wall (%.3f us each)\n",
            p->gpcId, p->statExecCalls, p->statExecWallS,
            p->statExecCalls ? p->statExecWallS * 1e6 / p->statExecCalls : 0.0);
    fprintf(stderr, "  gpc=%d bus service: %ld calls %.2fs wall (%.3f us each)\n",
            p->gpcId, p->statFlushCalls, p->statFlushWallS,
            p->statFlushCalls ? p->statFlushWallS * 1e6 / p->statFlushCalls : 0.0);
    fprintf(stderr, "  gpc=%d peer holds: %ld (%ld answered) %.2fs wall, %.3f ms each\n",
            p->gpcId, p->statHoldCalls, p->statHoldGot, p->statHoldWallS,
            p->statHoldCalls ? p->statHoldWallS * 1000.0 / p->statHoldCalls : 0.0);
    fprintf(stderr, "  gpc=%d wait loop: %.2fs wall delivered %.2fs sim (%.3f)\n",
            p->gpcId, p->statIdleLoopWallS, p->statIdleLoopSimS,
            p->statIdleLoopWallS > 0 ? p->statIdleLoopSimS / p->statIdleLoopWallS : 0.0);
    p->statLastReportSeconds = now;
}


/* THE RATE CAN CHANGE WHILE THE MACHINE RUNS.  YAGPC_RATE_FILE names a file
 * holding a number -- simulated seconds per wall second -- which simulatePASS's
 * session command `rate X` writes.  It is read twice a (wall) second from the
 * pacing and wait paths; a new value RE-ORIGINS the clocks (wall and
 * simulated both "now") before the factor changes, so time already run at
 * the old rate is never re-judged at the new one -- without that, a step
 * from 4x down to 1x would find the machine minutes "ahead" and sleep them
 * off, and a step up would find it minutes behind and repay them in a burst.
 * The point (Ron Burkey, 2026-10-06): run slow where there is something to
 * watch, fast through long quiet stretches, accepting that MEDS2 may drop
 * out while fast -- the open question being whether the displays come back
 * at 1x. */
static void rate_poll(RTPacer *p) {
    static const char *path = NULL;
    static int init = 0;
    if (!init) { init = 1; path = yagpc_getenv("YAGPC_RATE_FILE"); }
    if (path == NULL) return;
    double now = yagpc_monotonic_seconds();
    if (now - p->rateCheckSeconds < 0.5) return;
    p->rateCheckSeconds = now;
    FILE *f = fopen(path, "r");
    if (f == NULL) return;
    double v = 0.0;
    int ok = fscanf(f, "%lf", &v);
    fclose(f);
    if (ok != 1 || v < 0.0) return;
    if (v == 0.0) {                         /* PAUSE: hold the machine; nothing re-origins until a positive rate arrives */
        if (!p->paused) {
            p->paused = true;
            fprintf(stderr, "rtpacer: gpc=%d PAUSED at sim t=%.3f s\n", p->gpcId, p->cpu->elapsedTimeUs / 1e6);
        }
        return;
    }
    if (v == p->factor && !p->paused) return;
    bool wasPaused = p->paused;
    p->paused = false;
    p->wallStartSeconds = now;
    p->simStartUs = p->cpu->elapsedTimeUs;
    p->idleStartWallSeconds = now;
    p->idleStartSimUs = p->simStartUs;
    fprintf(stderr, "rtpacer: gpc=%d %s %g -> %g at sim t=%.3f s\n", p->gpcId, wasPaused ? "RESUMED, rate" : "rate", wasPaused ? 0.0 : p->factor, v,
            p->cpu->elapsedTimeUs / 1e6);
    p->factor = v;
}

bool rtpacer_paused(const RTPacer *p) { return p->paused; }

void rtpacer_pause_poll(RTPacer *p) {
    p->rateCheckSeconds = 0.0;              /* the half-second throttle off: a resume should not wait for it */
    rate_poll(p);
}

double rtpacer_ahead_ms(const RTPacer *p) {
    if (p->paused || !(p->factor > 0.0)) return 0.0;    /* held: neither ahead nor behind */
    double simMs = (p->cpu->elapsedTimeUs - p->simStartUs) / 1000.0 / p->factor;
    double wallMs = (yagpc_monotonic_seconds() - p->wallStartSeconds) * 1000.0;
    return simMs - wallMs;
}

void rtpacer_pace(RTPacer *p) {
    rate_poll(p);
    rtpacer_report(p);
    if (p->paused) return;
    double ahead = rtpacer_ahead_ms(p);
    if (ahead > p->minSleepMs) {
        double t0 = yagpc_monotonic_seconds();
        yagpc_sleep_seconds(ahead / 1000.0);
        p->statSleepSeconds += yagpc_monotonic_seconds() - t0;
    }
    /* NO REBASE WHEN MERELY BEHIND.  Falling behind is not a stall: the
     * host has the headroom to make it up (a wait state closes the gap at
     * once, ordinary execution by not sleeping), and writing it off is the
     * one thing that makes the simulated clock permanently slow.  A rebase
     * is for wall time during which the machine was genuinely STOPPED --
     * a debugger pause -- and rtpacer_resync() is the only caller that
     * describes that. */
}

void rtpacer_rebase(RTPacer *p, RTPaceRebaseWhy why) {
    /* A rebase FORGETS whatever the simulation was behind by: the origin
     * moves to now and the deficit is never made up.  That is deliberate
     * (see STALL_REBASE_MS), but it is also the only way the simulated
     * clock can permanently run slow against the wall, so count what is
     * being written off -- a display clock losing a third of real time
     * shows up here and nowhere else. */
    double behindMs = -rtpacer_ahead_ms(p);
    if (behindMs > 0.0) {
        p->statRebaseCalls++;
        p->statRebaseLostMs += behindMs;
        p->statRebaseWhyCalls[why]++;
        p->statRebaseWhyMs[why] += behindMs;
    }
    p->wallStartSeconds = yagpc_monotonic_seconds();
    p->simStartUs = p->cpu->elapsedTimeUs;
}

void rtpacer_note_idle_loop(RTPacer *p, double wallSeconds, double simSeconds) {
    p->statIdleLoopWallS += wallSeconds;
    p->statIdleLoopSimS += simSeconds;
}

void rtpacer_note_peer_hold(RTPacer *p, double wallSeconds, bool got) {
    p->statHoldWallS += wallSeconds;
    p->statHoldCalls++;
    if (got) p->statHoldGot++;
}

void rtpacer_note_bus_service(RTPacer *p, double wallSeconds) {
    p->statFlushWallS += wallSeconds;
    p->statFlushCalls++;
}

void rtpacer_note_exec(RTPacer *p, double wallSeconds) {
    p->statExecWallS += wallSeconds;
    p->statExecCalls++;
}

double rtpacer_wall_ms(const RTPacer *p) {
    return (yagpc_monotonic_seconds() - p->wallBirthSeconds) * 1000.0;
}

const char *rtpacer_result_name(RTPaceResult why) {
    switch (why) {
        case RTPACE_RESUMED: return "resumed";
        case RTPACE_MASKED:  return "masked";
        case RTPACE_TIMEOUT: return "timeout";
        default:             return "waiting";
    }
}

void rtpacer_enter_idle(RTPacer *p) {
    p->idleStartWallSeconds = yagpc_monotonic_seconds();
    p->idleStartSimUs = p->cpu->elapsedTimeUs;
}

/* Carry the wait state forward to the wall clock: advance simulated time
 * to cover the wall time elapsed since rtpacer_enter_idle(), servicing
 * interrupts as each step lands. */
RTPaceResult rtpacer_advance_idle(RTPacer *p) {
    rate_poll(p);
    rtpacer_report(p);
    if (p->paused) {                        /* held: no time passes, and a long pause is not an idle timeout */
        p->idleStartWallSeconds = yagpc_monotonic_seconds();
        p->idleStartSimUs = p->cpu->elapsedTimeUs;
        return RTPACE_WAITING;
    }
    double statT0 = yagpc_monotonic_seconds();
    p->statIdleCalls++;
    if (psw_get_wait_state(&p->cpu->psw)) {
        if (!cpu_can_wake(p->cpu)) return RTPACE_MASKED;

        /* MEASURED AGAINST THE RUN'S OWN ORIGIN, not against the moment
         * this wait began.  Anchoring on the wait's start made the loop
         * track the wall clock 1:1 from wherever it happened to be, so a
         * deficit accrued while executing was PRESERVED through the wait
         * and then thrown away by the rebase on wake -- while any lead was
         * slept off by rtpacer_pace().  Leads surrendered and deficits
         * destroyed: the simulated clock could only ever lose, and lost a
         * third of real time.
         *
         * The wait state is exactly where the time is won back.  The
         * machine is idle, nothing observable happens, and the next event
         * is already determined, so simulated time may run ahead of the
         * host as fast as it likes -- up to, and never past, the wall
         * clock.  cpu_advance_idle_ns() still stops at the next timer
         * expiry and the instant the wait clears, so no interrupt is taken
         * late or early. */
        double owedNs = -rtpacer_ahead_ms(p) * 1e6 * p->factor;
        double cap = idle_catchup_max_ns();
        if (owedNs > cap) {
            /* Bounded per call so a pathological gap is closed over
             * several passes rather than in one jump.  NOT dropped: the
             * remainder is still owed and the next call still sees it. */
            p->statCappedCalls++;
            owedNs = cap;
        }
        if (owedNs > 1e6 && yagpc_getenv("YAGPC_IDLE_CATCHUP_TRACE") != NULL)
            fprintf(stderr, "CATCHUP gpc=%d repaid %.3f ms of simulated time "
                            "in one pass (cap %.3f ms, FCOS sync timeout "
                            "3.85 ms) t=%.6f\n",
                    p->gpcId, owedNs / 1e6, cap / 1e6,
                    p->cpu->elapsedTimeUs / 1e6);
        if (owedNs > 0.0) cpu_advance_idle_ns(p->cpu, owedNs);
    }
    if (!psw_get_wait_state(&p->cpu->psw)) {
        /* No rebase on wake either: the deficit is real and recoverable. */
        return RTPACE_RESUMED;
    }
    p->statIdleWallSeconds += yagpc_monotonic_seconds() - statT0;
    double idleMs = (yagpc_monotonic_seconds() - p->idleStartWallSeconds) * 1000.0;
    return idleMs > p->idleTimeoutMs ? RTPACE_TIMEOUT : RTPACE_WAITING;
}

/* Called when the machine starts running again after the HOST stopped it
 * -- a debugger halt, most obviously.  Forgets the wall time that passed
 * while it was stopped, for the reasons in STALL_REBASE_MS. */
void rtpacer_resync(RTPacer *p) {
    rtpacer_rebase(p, RTPACE_REBASE_RESYNC);
    p->idleStartWallSeconds = yagpc_monotonic_seconds();
    p->idleStartSimUs = p->cpu->elapsedTimeUs;
}

