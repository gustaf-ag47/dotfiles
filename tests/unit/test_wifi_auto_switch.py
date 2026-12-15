import importlib.machinery
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[2] / 'bin/wifi-auto-switch'
spec = importlib.util.spec_from_loader('wifi', importlib.machinery.SourceFileLoader('wifi', str(path)))
wifi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wifi)

HOME = [{'uuid': 'home-id', 'ssid': 'home'}]


class UpdateTests(unittest.TestCase):
    def test_manual_hotspot_at_home_is_kept(self):
        state = {'previous': 'home-id'}
        for t in range(0, 3600, 30):
            self.assertIsNone(wifi.update(state, HOME, {'home': 80}, t))

    def test_arriving_somewhere_else_switches_after_two_minutes(self):
        state = {'previous': 'office-id'}
        self.assertIsNone(wifi.update(state, HOME, {'home': 70}, 0))
        self.assertIsNone(wifi.update(state, HOME, {'home': 70}, 90))
        self.assertEqual(wifi.update(state, HOME, {'home': 70}, 120), HOME[0])

    def test_returns_after_leaving_and_coming_back(self):
        state = {'previous': 'home-id'}
        for t in range(0, 600, 30):  # out of the building
            self.assertIsNone(wifi.update(state, HOME, {}, t))
        self.assertIsNone(wifi.update(state, HOME, {'home': 70}, 600))
        self.assertIsNone(wifi.update(state, HOME, {'home': 70}, 690))
        self.assertEqual(wifi.update(state, HOME, {'home': 70}, 720), HOME[0])

    def test_brief_dropout_does_not_count_as_leaving(self):
        state = {'previous': 'home-id'}
        wifi.update(state, HOME, {'home': 80}, 0)
        wifi.update(state, HOME, {}, 30)  # one missed scan
        for t in range(60, 900, 30):
            self.assertIsNone(wifi.update(state, HOME, {'home': 80}, t))

    def test_flicker_at_edge_restarts_return_timer(self):
        state = {'previous': 'home-id'}
        for t in range(0, 120, 30):
            wifi.update(state, HOME, {}, t)
        wifi.update(state, HOME, {'home': 60}, 120)
        wifi.update(state, HOME, {'home': 10}, 180)  # walked away again
        self.assertIsNone(wifi.update(state, HOME, {'home': 60}, 210))
        self.assertIsNone(wifi.update(state, HOME, {'home': 60}, 300))
        self.assertEqual(wifi.update(state, HOME, {'home': 60}, 330), HOME[0])


class MainTests(unittest.TestCase):
    def run_main(self, directory, active, visible, now):
        def nm(*args):
            if args == ('radio', 'wifi'):
                return 'enabled'
            if 'GENERAL.CON-UUID' in args:
                return active
            if 'SSID,SIGNAL' in args:
                return '\n'.join(f'{s}:{n}' for s, n in visible.items())
            return ''
        with patch.object(wifi, 'CONFIG', Path(directory) / 'config'), \
                patch.object(wifi, 'STATE', Path(directory) / 'state'), \
                patch.object(wifi.time, 'time', return_value=now), \
                patch.object(wifi, 'nm', side_effect=nm) as call:
            wifi.main()
        return [c.args for c in call.call_args_list if c.args[0] == 'connection']

    def test_manual_switch_at_home_then_trip_and_return(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'config').write_text(json.dumps(
                {'device': 'wlan0', 'hotspots': ['phone'], 'preferred': HOME}))
            self.run_main(directory, 'home-id', {'home': 80}, 0)  # at home
            for t in range(30, 600, 30):  # manual switch, still in range
                self.assertEqual(self.run_main(directory, 'phone', {'home': 80}, t), [])
            for t in range(600, 900, 30):
                self.assertEqual(self.run_main(directory, 'phone', {}, t), [])
            for t in range(900, 1020, 30):
                self.assertEqual(self.run_main(directory, 'phone', {'home': 80}, t), [])
            self.assertEqual(self.run_main(directory, 'phone', {'home': 80}, 1020),
                             [('connection', 'up', 'uuid', 'home-id', 'ifname', 'wlan0')])
            # Back on home Wi-Fi: the hotspot session is forgotten.
            self.run_main(directory, 'home-id', {'home': 80}, 1050)
            self.assertEqual(json.loads((Path(directory) / 'state').read_text()),
                             {'previous': 'home-id'})


if __name__ == '__main__':
    unittest.main()
