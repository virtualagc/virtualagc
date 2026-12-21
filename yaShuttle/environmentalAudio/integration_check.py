"""Silent Linux test for the proposed discretePanel patch, on an unused base."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parent
PANEL = ROOT.parent/'discretePanel'


def main(base):
    os.environ.update(NSTS_NO_AUDIO='1', NSTS_BUS_PORT_BASE=str(base),
                      NSTS_ENV_AUDIO='1')
    sys.path.insert(0, str(PANEL))
    import flightwizard as wizard
    import simulatePASS as sim
    import panelO6
    import MEDS2
    import crewscript as crew
    import stsKeyboard
    for mission in wizard.WM.MISSIONS:
        for combo in mission['combos']:
            table, order = wizard.scenarios_for(combo)
            for scenario in order:
                assert wizard.defaults_for(table[scenario])['ambience'] is False
    sc = wizard.SCENARIOS['ipl']
    opts = wizard.defaults_for(sc)
    opts['ambience'] = True
    _, env, _ = wizard.build('ipl', sc, opts, 'unused', '.', base, None, [], {})
    assert env['NSTS_ENV_AUDIO'] == '1'
    launcher = Mock()
    sim.start_environmental_audio(launcher, sys.executable, dict(os.environ), base)
    launcher.start.assert_not_called()
    with tempfile.TemporaryDirectory() as temp:
        log = Path(temp)/'session.jsonl'
        script = Path(temp)/'human.script'
        launcher = sim.Launcher(temp)
        try:
            launcher.start('recordscript', [sys.executable, '-B', 'recordscript.py',
                           '--port-base', str(base), str(script)], str(PANEL))
            child = launcher.start('environmentalAudio', [sys.executable, '-B',
                str(ROOT/'environmentalAudio.py'), 'live', '--port-base', str(base),
                '--record', str(log), '--no-play', '--station', 'fwd',
                '--parent-stdin', '--wait-for-start'], str(PANEL))
            time.sleep(.7)
            crew.send_control('station all', base)
            crew.environmental_event('monitor mute')
            crew.environmental_event('levels 0 -23 0 0 0 mute')
            crew.environmental_event('button fwd PRESTART')
            time.sleep(.15)
            assert child.poll() is None and not log.exists()
            child.stdin.write(b'G')
            child.stdin.flush()
            for _ in range(60):
                if child.poll() is not None:
                    raise RuntimeError((Path(temp)/'environmentalAudio.log').read_text())
                if log.exists() and log.stat().st_size and script.exists():
                    break
                time.sleep(.05)
            time.sleep(.25)
            assert child.pid in {r[0] for r in wizard.run_processes({base})}
            bus = crew.Bus()
            for key in crew.key_codes(['KB1','1','2','EXEC']):
                bus.send_key(key)
            keyboard = stsKeyboard.KeyboardBus(1)
            assert keyboard.send(crew.SCAN['ACK'])
            crew.send_record('kb1','keys KB1 ACK',base)
            panel = object.__new__(panelO6.PanelO6)
            panel._changed = lambda: None
            panel.mode = ['HALT']
            panel.ipl = [False]
            panel._environmental_audio = True
            panel._rec_quiet = 1
            panel._set_mode(0, 'RUN')
            panel._set_mode(0, 'RUN')
            panel._set_ipl(0, True)
            panel._set_ipl(0, False)
            panel._rec_quiet = 0
            panel._set_mode(0, 'HALT')
            time.sleep(.1)
            crew.send_control('station aft',base)
            time.sleep(.1)
            mdu = SimpleNamespace(currentMenu={0: {}}, lruName='AFD1')
            MEDS2.MDU.handleEdgekey(mdu,0)
            MEDS2.MDU.handleEdgekey(mdu,1)
            crew.environmental_event('monitor mute')
            crew.environmental_event('monitor listen')
            crew.environmental_event('levels 0 -15 0 2 0 0 -9')
            time.sleep(.4)
            launcher.stop(keep={'environmentalAudio'})
            assert child.poll() is None
        finally:
            launcher.stop()
        assert child.returncode == 0, (Path(temp)/'environmentalAudio.log').read_text()
        data = list(map(json.loads,log.read_text().splitlines()))
        print([(r['feed'],r.get('kind'),r.get('key')) for r in data])
        assert data[-1]['feed']=='end' and data[-1]['dropped']==0
        assert [r['station'] for r in data if r['feed']=='station']==['all','aft']
        assert data[0]['station']=='all' and data[1]['elapsed_ns']==0
        assert data[0]['mix']['cabin']==-23 and data[0]['mix']['docking'] is None
        assert [r['mix']['ascent'] for r in data if r['feed']=='levels']==[2]
        assert data[0]['mix']['airflow']==0
        assert [r['mix']['airflow'] for r in data if r['feed']=='levels']==[-9]
        controls = [r for r in data if r['feed']=='control']
        assert [r['kind'] for r in controls].count('keyboard') == 4
        assert [r['kind'] for r in controls].count('switch') == 2
        assert [r['kind'] for r in controls].count('edgekey') == 1
        assert len(controls)==7
        human = script.read_text()
        print(human)
        assert 'ACK' in human and 'EXEC' not in human and 'mode halt' in human
        assert not any(r['feed']=='monitor' for r in data)
        # Simulate losing the parent without executing its cleanup handler.
        orphan = Path(temp)/'orphan.jsonl'
        argv = [sys.executable, '-B', str(ROOT/'environmentalAudio.py'), 'live',
                '--port-base', str(base), '--record', str(orphan), '--no-play', '--parent-stdin']
        child = subprocess.Popen(argv, stdin=subprocess.PIPE)
        try:
            time.sleep(.6)
            child.stdin.close()
            assert child.wait(timeout=3) == 0
            assert json.loads(orphan.read_text().splitlines()[-1])['feed']=='end'
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait()
        cancelled = Path(temp)/'cancelled.jsonl'
        argv[argv.index(str(orphan))] = str(cancelled)
        with subprocess.Popen(argv+['--wait-for-start'], stdin=subprocess.PIPE) as child:
            time.sleep(.5)
            assert child.poll() is None
            child.stdin.close()
            assert child.wait(timeout=3) == 0 and not cancelled.exists()
        print('Integration passed')


if __name__ == '__main__':
    main(int(sys.argv[1]))
