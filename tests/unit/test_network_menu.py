import importlib.machinery
import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[2] / 'bin/network-menu'
spec = importlib.util.spec_from_loader('network_menu', importlib.machinery.SourceFileLoader('network_menu', str(path)))
menu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(menu)


class NetworkMenuTests(unittest.TestCase):
    def test_picker_inherits_clean_gtk_theme(self):
        with patch.object(menu.subprocess, 'run') as run:
            menu.run('networkmanager_dmenu', '--config', 'test.ini')
            self.assertEqual(run.call_args.kwargs['env']['GTK_THEME'], 'Adwaita:dark')

    def test_wifi_uses_networkmanager_picker(self):
        with patch.object(menu.sys, 'argv', ['network-menu', 'wifi']), \
                patch.object(menu, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(menu.main(), 0)
            args = run.call_args.args
            self.assertEqual(args[:2], ('networkmanager_dmenu', '--config'))
            self.assertTrue(Path(args[2]).is_file())

    def test_manage_uses_graphical_editor(self):
        with patch.object(menu.sys, 'argv', ['network-menu', 'manage']), \
                patch.object(menu, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(menu.main(), 0)
            run.assert_called_once_with('nm-connection-editor')

    def test_escaped_fields(self):
        self.assertEqual(menu.fields(r'id:Office\: West\\East:802-11-wireless:wlan0'),
                         ['id', 'Office: West\\East', '802-11-wireless', 'wlan0'])

    def test_profiles_exclude_bridges(self):
        with patch.object(menu, 'run', return_value=subprocess.CompletedProcess([], 0,
                'a:Phone:802-11-wireless:\nb:docker:bridge:docker0\n')):
            self.assertEqual(menu.profiles(), [['a', 'Phone', '802-11-wireless', '']])

    def test_default_action_is_picker(self):
        with patch.object(menu.sys, 'argv', ['network-menu']), \
                patch.object(menu, 'picker', return_value=0) as picker:
            self.assertEqual(menu.main(), 0)
            picker.assert_called_once()

    def test_picker_replaces_stale_instance(self):
        with patch.object(menu, 'run', return_value=subprocess.CompletedProcess([], 1)) as run:
            menu.picker()
            commands = [c.args[:2] for c in run.call_args_list]
            self.assertLess(commands.index(('pkill', '-x')), commands.index(('networkmanager_dmenu', '--config')))

    def test_iphone_prefers_own_phone_by_uuid(self):
        rows = [['other', "Anca's iPhone", '802-11-wireless', ''],
                ['own', 'iPhone', '802-11-wireless', ''],
                ['home', 'TN-HC8746', '802-11-wireless', 'wlan0']]
        with patch.object(menu, 'profiles', return_value=rows), \
                patch.object(menu, 'connect', return_value=0) as connect:
            self.assertEqual(menu.iphone(), 0)
            connect.assert_called_once_with('own')

    def test_iphone_missing_notifies(self):
        with patch.object(menu, 'profiles', return_value=[]), \
                patch.object(menu, 'notify') as notify, patch.object(menu, 'connect') as connect:
            self.assertEqual(menu.iphone(), 1)
            notify.assert_called_once()
            connect.assert_not_called()


if __name__ == '__main__':
    unittest.main()
