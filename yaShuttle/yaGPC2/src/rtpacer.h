/* Real-time pacer for the AP-101S simulator.
 *
 * Keeps accumulated simulated CPU time aligned with the WALL CLOCK, so
 * the simulator executes at approximately the speed of the real machine.
 * Ported from gpc/rtpacer.coffee.
 *
 * WHY THIS IS NOT THE SAME AS --time-scale.  Both throttle a simulation
 * that would otherwise run flat out, but they answer different questions.
 * --time-scale (run.c's batchrunner_pace) sleeps off a lead that a
 * program builds up by FAST-FORWARDING: a HAL/S task that WAITs consumes
 * no host time, so the CLI sleeps to stop the virtual clock outrunning
 * the wall clock.  It never makes simulated time advance on its own.
 *
 * A machine sitting in the AP-101S wait state needs the opposite.  There
 * are no instructions to pace; the thing that ends the wait is an
 * interrupt from somewhere else -- an interval timer, the IOP, or a
 * peripheral answering on a bus -- and the simulated clock has to keep
 * moving for any of them to happen.  Free-running it (the previous
 * behaviour) advances simulated time as fast as the host can manage,
 * which is precisely what breaks a real peripheral: a bus receive time
 * out is measured in SIMULATED time, so a reply that is a millisecond
 * away in wall-clock terms arrives to a transaction that timed out
 * "hours" ago.  Sharing a speed-up FACTOR is not enough; the two clocks
 * have to be re-tied to each other often enough to stay inside the
 * tolerance the protocol allows.
 *
 * So the wait state is paced the other way round: elapsed WALL time is
 * converted into simulated time and handed to cpu_advance_idle_ns(),
 * which spends it on the timers and the IOP's slices.  That is what
 * keeps this emulator's clock and an external peripheral's clock
 * together, and it is why driving a real MMU or MEDS needs --real-time
 * rather than just a --time-scale.
 */
#ifndef YAGPC_RTPACER_H
#define YAGPC_RTPACER_H

#include <stdbool.h>

struct CPU;

typedef struct {
    struct CPU *cpu;
    double factor;          /* speed multiplier; 2.0 = twice real speed */
    double rateCheckSeconds; /* when YAGPC_RATE_FILE was last read (wall) */
    bool paused;             /* the rate file says 0: the machine is held, no clock moves (see rate_poll) */
    double idleTimeoutMs;   /* give up on a wait after this much wall time */
    double minSleepMs;      /* sleep off a lead only past this (--rt-min-sleep-ms) */
    double idlePollSeconds; /* sleep between wait passes (--rt-idle-poll-ms) */

    double wallStartSeconds;  /* pacing baseline, re-based after idle */
    double simStartUs;
    double wallBirthSeconds;  /* fixed start, for reporting */

    double idleStartWallSeconds;
    double idleStartSimUs;

    /* YAGPC_PACETRACE accounting: how the wall clock was actually spent.
     * The simulation running slower than the rate it was asked for is
     * invisible from inside -- everything time-derived just scales -- so
     * it needs to be measured rather than inferred. */
    double statLastReportSeconds;
    double statIdleWallSeconds;   /* wall spent inside advance_idle */
    double statSleepSeconds;      /* wall spent sleeping off a lead */
    long   statIdleCalls;
    long   statCappedCalls;       /* advances that hit IDLE_CATCHUP_MAX_NS */
    double statCappedLostMs;      /* simulated time dropped by those caps */
    long   statRebaseCalls;       /* rebases that dropped a deficit */
    double statRebaseLostMs;      /* wall time those rebases wrote off */
    long   statRebaseWhyCalls[4]; /* by RTPaceRebaseWhy */
    double statRebaseWhyMs[4];
    double statIdleLoopWallS;     /* wall spent in the whole wait loop */
    double statIdleLoopSimS;      /* simulated time the loop delivered */
    double statFlushWallS;        /* wall spent servicing the bus sockets */
    long   statFlushCalls;
    double statExecWallS;         /* wall spent inside ap101_exec1 */
    long   statExecCalls;
    double statHoldWallS;         /* wall spent holding for a bus peer */
    long   statHoldCalls;         /* holds that actually waited */
    long   statHoldGot;           /* ... and got their reply */
    /* Which computer this paces.  Only for the YAGPC_PACETRACE line: with
     * several machines the reports interleave, and an unlabelled one cannot
     * be matched to the computer whose rate it describes. */
    int gpcId;
} RTPacer;

/* Why a paced wait ended. */
typedef enum {
    RTPACE_RESUMED,   /* an interrupt woke the CPU (pacing re-baselined) */
    RTPACE_MASKED,    /* all system interrupts masked; nothing can wake it */
    RTPACE_TIMEOUT,   /* no wakeup within idleTimeoutMs of wall time */
    RTPACE_WAITING,   /* still waiting; call again */
} RTPaceResult;

void rtpacer_init(RTPacer *p, struct CPU *cpu, double factor, double idleTimeoutMs);

/* Milliseconds of wall time the simulation is ahead of the wall clock
 * (negative when the simulation is behind). */
/* PAUSE: a rate of 0 in the rate file holds the machine -- no simulated time passes and nothing is written off, so the computer's clock,
 * the vehicle's physics and its time of day all stand still, and any positive rate carries on from the same instant.  The run loop asks
 * rtpacer_paused() and, while it is true, keeps the bus and the snapshot machinery serviced instead of executing; rtpacer_pause_poll()
 * reads the rate file at once (rather than twice a second) so that a resume is prompt. */
bool rtpacer_paused(const RTPacer *p);
void rtpacer_pause_poll(RTPacer *p);

double rtpacer_ahead_ms(const RTPacer *p);

/* Called between instruction chunks: sleep off any lead over real time. */
void rtpacer_pace(RTPacer *p);

/* Restart the pacing baseline at "now". */
/* Why a rebase is happening -- only for the YAGPC_PACETRACE accounting,
 * which is useless without it: every call site writes off time the same
 * way, and the question is always WHICH one is doing it. */
typedef enum {
    RTPACE_REBASE_PACE = 0,    /* fell behind while executing */
    RTPACE_REBASE_WAKE = 1,    /* left a wait state */
    RTPACE_REBASE_PEER = 2,    /* held for a peripheral on the bus */
    RTPACE_REBASE_RESYNC = 3   /* host stopped the machine (debugger) */
} RTPaceRebaseWhy;

void rtpacer_rebase(RTPacer *p, RTPaceRebaseWhy why);

/* What one complete pass through the caller's wait loop cost in wall time
 * and delivered in simulated time.  The loop's SLEEP is outside this
 * module, so statIdleWallSeconds alone cannot say whether a wait state
 * keeps up with the wall clock -- and a wait state is where this machine
 * spends most of its life. */
void rtpacer_note_idle_loop(RTPacer *p, double wallSeconds, double simSeconds);

/* Wall time the machine spent stopped, waiting for a peripheral in another
 * process to answer a bus command.  Simulated time does not advance across
 * it, so it is a direct debit against real time and has to be visible. */
void rtpacer_note_peer_hold(RTPacer *p, double wallSeconds, bool got);

/* Wall time spent draining and flushing the bus sockets.  Simulated time
 * does not advance across it either, so if it is being done per
 * instruction it competes directly with real time. */
void rtpacer_note_bus_service(RTPacer *p, double wallSeconds);
void rtpacer_note_exec(RTPacer *p, double wallSeconds);

/* Called when the machine starts running again after the HOST stopped it
 * (a debugger halt).  Forgets the wall time that passed meanwhile: the
 * peripheral's datagrams from that window are already lost, and repaying
 * the gap as simulated time would only run every outstanding bus
 * transaction past its receive time out. */
void rtpacer_resync(RTPacer *p);

/* Sit in the wait state at the real-time rate until an interrupt clears
 * it, or until nothing can.
 *
 * The two halves are exposed separately because the caller has to keep
 * control: a blocking loop in here swallows Ctrl-C, and the runner needs
 * to poll for it between turns.  Call rtpacer_enter_idle() once, then
 * rtpacer_advance_idle() repeatedly, sleeping RTPACE_IDLE_POLL_SECONDS
 * between turns, until it returns something other than RTPACE_WAITING. */
#define RTPACE_IDLE_POLL_SECONDS 0.001

/* How far behind the wall clock is worth fast-forwarding for.  The wait
 * loop skips its sleep while behind by more than this, so that simulated
 * time catches up; without a threshold it skipped the sleep whenever the
 * deficit was so much as a nanosecond and spun on the clock -- 747 million
 * passes in a 170 s run, and clock_gettime costs about 15 ns a call. */
#define RTPACE_CATCHUP_MS 0.25
void rtpacer_enter_idle(RTPacer *p);
RTPaceResult rtpacer_advance_idle(RTPacer *p);

/* Bound one wait-state pass, in nanoseconds of simulated time.  run.c sets
 * this when a vehicle barrier is active; see the note in rtpacer.c. */
void rtpacer_set_idle_cap_ns(double ns);

/* Wall milliseconds since the pacer was created, for reporting. */
double rtpacer_wall_ms(const RTPacer *p);

/* Human-readable form of a result, for stop reasons. */
const char *rtpacer_result_name(RTPaceResult why);

#endif
