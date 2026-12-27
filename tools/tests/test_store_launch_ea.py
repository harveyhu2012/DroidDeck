import base64
import errno
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / 'linuxfs/overlay/usr/local/bin'
loader = importlib.machinery.SourceFileLoader('droiddeck_store_launch_ea', str(BIN / 'droiddeck-store-launch'))
spec = importlib.util.spec_from_loader(loader.name, loader)
store = importlib.util.module_from_spec(spec)
loader.exec_module(store)


class EaHook(unittest.TestCase):
    def test_wmi_output_reads_the_value_under_the_header(self):
        text = 'Manufacturer  \r\r\nThe Wine Project  \r\r\n\r\r\n'
        self.assertEqual(store.wmi_value(text), 'The Wine Project')
        self.assertEqual(store.wmi_value(store.decode_output('Name\r\nFEX CPU\r\n'.encode('utf-16'))), 'FEX CPU')
        self.assertEqual(store.wmi_value(''), '')

    def test_registry_points_the_game_keys_at_the_install_folder(self):
        sidecar = {'id': 'Origin.OFR.50.0001', 'title': 'Mass Effect 3', 'extra': {'registry': json.dumps([
            [r'HKEY_LOCAL_MACHINE\SOFTWARE\EA Games\Game', 'Install Dir'],
            [r'HKLM\SOFTWARE\Respawn\Titanfall2', 'Install Dir'],
            [r'HKEY_CLASSES_ROOT\x', 'y'],
        ])}}
        entries = store.ea_registry_entries(Path('/root/Games/Stores/EA/Game'), sidecar)
        self.assertIn((r'HKEY_LOCAL_MACHINE\SOFTWARE\Origin', 'ClientPath', store.EA_CLIENT), entries)
        game = [e for e in entries if e[1] == 'Install Dir']
        self.assertEqual([e[0] for e in game], [r'HKEY_LOCAL_MACHINE\SOFTWARE\EA Games\Game', r'HKEY_LOCAL_MACHINE\SOFTWARE\Respawn\Titanfall2'])
        self.assertEqual(game[0][2], 'Z:' + '\\'.join(['', 'root', 'Games', 'Stores', 'EA', 'Game', '']))
        self.assertIn((r'HKEY_LOCAL_MACHINE\SOFTWARE\EA Games\Game', 'DisplayName', 'Mass Effect 3'), entries)
        self.assertIn((r'HKEY_LOCAL_MACHINE\SOFTWARE\Respawn\Titanfall2', 'DisplayName', 'Mass Effect 3'), entries)

    def test_the_games_exe_maps_to_its_launcher_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'Game'
            (folder / 'bin').mkdir(parents=True)
            for name in ('bin/Game.exe', 'bin/Other.exe', store.LAUNCHER):
                (folder / name).write_text('x')
            sidecar = {'store': 'ea', 'id': 'Origin.OFR.50.1', 'exe': 'bin/Game.exe', 'launcher': store.LAUNCHER}
            (folder / store.SIDECAR).write_text(json.dumps(sidecar))
            self.assertEqual(store.store_launcher(str(folder / 'bin/Game.exe')), str(folder / store.LAUNCHER))
            self.assertEqual(store.store_launcher(str(folder / 'bin/game.exe')), str(folder / store.LAUNCHER))
            self.assertIsNone(store.store_launcher(str(folder / 'bin/Other.exe')))
            self.assertIsNone(store.store_launcher(str(Path(tmp) / 'Elsewhere.exe')))
            (folder / store.SIDECAR).write_text(json.dumps(dict(sidecar, launcher='')))
            self.assertIsNone(store.store_launcher(str(folder / 'bin/Game.exe')))

    def test_a_symlinked_or_deep_exe_still_finds_its_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'Game'
            deep = folder / 'a/b/c/d/e/f'
            deep.mkdir(parents=True)
            (deep / 'Game.exe').write_text('x')
            (folder / store.LAUNCHER).write_text('x')
            sidecar = {'store': 'ea', 'id': 'Origin.OFR.50.1', 'exe': 'a/b/c/d/e/f/Game.exe', 'launcher': store.LAUNCHER}
            (folder / store.SIDECAR).write_text(json.dumps(sidecar))
            link = Path(tmp) / 'x/y/z/Link.exe'
            link.parent.mkdir(parents=True)
            link.symlink_to(deep / 'Game.exe')
            expected = str(folder.resolve() / store.LAUNCHER)
            self.assertEqual(store.store_launcher(str(deep / 'Game.exe')), expected)
            self.assertEqual(store.store_launcher(str(link)), expected)
            self.assertIsNone(store.find_store_game([str(deep / 'Game.exe')]))

    def test_a_symlinked_exe_finds_the_sidecar_beside_the_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / 'Real/Game.exe'
            outside.parent.mkdir()
            outside.write_text('x')
            folder = Path(tmp) / 'Game'
            folder.mkdir()
            (folder / store.LAUNCHER).write_text('x')
            (folder / 'Game.exe').symlink_to(outside)
            sidecar = {'store': 'ea', 'id': 'Origin.OFR.50.1', 'exe': 'Game.exe', 'launcher': store.LAUNCHER}
            (folder / store.SIDECAR).write_text(json.dumps(sidecar))
            self.assertEqual(store.store_launcher(str(folder / 'Game.exe')), str(folder / store.LAUNCHER))
            self.assertIsNone(store.store_launcher(str(outside)))

    def test_legacy_games_are_registered_by_content_id(self):
        sidecar = {'id': 'Origin.OFR.50.0005237', 'title': 'Mass Effect 3 (2012)',
                   'extra': {'contentIds': '71073,71183, bad id', 'displayName': 'Mass Effect 3', 'locale': 'fr_FR'}}
        entries = store.ea_registry_entries(Path('/root/Games/ME3'), sidecar)
        key = r'HKEY_LOCAL_MACHINE\SOFTWARE\Origin Games' + '\\'
        self.assertIn((key + '71073', 'DisplayName', 'Mass Effect 3'), entries)
        self.assertIn((key + '71183', 'Locale', 'fr_FR'), entries)
        self.assertFalse(any('bad id' in e[0] for e in entries))

    def test_cpuid_probe_is_a_32_bit_console_program(self):
        import struct
        exe = store.cpuid_exe()
        self.assertEqual(exe[:2], b'MZ')
        self.assertEqual(exe[0x40:0x44], b'PE\0\0')
        self.assertEqual(struct.unpack_from('<H', exe, 0x44)[0], 0x14C)
        self.assertEqual(struct.unpack_from('<H', exe, 0x58)[0], 0x10B)
        self.assertEqual(struct.unpack_from('<H', exe, 0x58 + 68)[0], 3)
        self.assertIn(b'KERNEL32.dll', exe)
        self.assertEqual(len(exe), 0x400)

    def test_origin_stub_is_a_windowless_program_installed_once(self):
        import struct
        exe = store.origin_stub_exe()
        self.assertEqual(exe[:2], b'MZ')
        self.assertEqual(struct.unpack_from('<H', exe, 0x58 + 68)[0], 2)
        self.assertIn(b'Sleep', exe)
        self.assertEqual(exe[0x208:0x20A], b'\xeb\xf6')
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(store.install_origin_stub(tmp), 'written')
            self.assertEqual(store.install_origin_stub(tmp), 'ready')
            self.assertTrue((Path(tmp) / 'pfx/drive_c/Program Files (x86)/Origin/Origin.exe').is_file())
        self.assertTrue(store.EA_CLIENT.endswith('Origin.exe'))

    def test_cpuid_output_is_decoded_as_the_game_sees_it(self):
        raw = bytes.fromhex('1600000047656e756e74656c696e654961060a00000805000f23d882fffb8b27436f727465782d4135323000000000000000000000000000000000000000000000000000000000000000000000000000')
        self.assertEqual(store.cpuid_values(raw), {'cpuVendor': 'GenuineIntel', 'cpuEax': '000A0661', 'cpuEdx': '278BFBFF',
                                                   'cpuEcx': '82d8230f', 'cpuBrand': 'Cortex-A520'})
        self.assertEqual(store.cpuid_values(b''), {})

    def test_touchup_arguments_fill_locale_and_folder(self):
        install = r'Z:\root\My Game'
        args = store.touchup_args('-locale {locale} -installPath "{installLocation}" /silent', 'fr_FR', install)
        self.assertEqual(args, ['-locale', 'fr_FR', '-installPath', install, '/silent'])

    def test_licences_stay_inside_the_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = base64.b64encode(b'licence').decode()
            written = store.write_licenses(tmp, [
                {'path': 'ProgramData/Electronic Arts/EA Services/License/X.dlf', 'data': data},
                {'path': '../escape.dlf', 'data': data},
                {'path': '/abs.dlf', 'data': data},
            ])
            self.assertEqual(written, 1)
            self.assertEqual((Path(tmp) / 'pfx/drive_c/ProgramData/Electronic Arts/EA Services/License/X.dlf').read_bytes(), b'licence')

    def test_prepare_asks_the_app_and_writes_the_licence(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat = Path(tmp) / 'compat'
            (compat / 'pfx').mkdir(parents=True)
            (compat / 'pfx/user.reg').write_text('')
            probe = {key: 'x' for key in store.EA_PROBE_FIELDS}
            (compat / 'pfx' / store.EA_HARDWARE).write_text(json.dumps(probe))
            folder = Path(tmp) / 'game'
            folder.mkdir()
            asked = {}

            def fake_ask(channel, request, timeout=5.0, claim=False):
                asked.update(request)
                return {'ok': True, 'lsx': True, 'license': 'ok v4', 'licenses': [{'path': 'ProgramData/L/x.dlf', 'data': base64.b64encode(b'z').decode()}]}

            with patch.object(store, 'ask', fake_ask), patch.object(store, 'ea_registry', lambda *a, **k: 'ready'), \
                    patch.object(store, 'ea_touchup', lambda *a, **k: 'none'), patch.dict('os.environ', {'DD_STORE_PROTON': ''}):
                store.prepare_ea(folder, {'id': 'Origin.OFR.1'}, str(compat), str(Path(tmp) / 'launch'))
            self.assertEqual(asked['op'], 'ea-prepare')
            self.assertEqual(asked['hardware'], probe)
            self.assertEqual((compat / 'pfx/drive_c/ProgramData/L/x.dlf').read_bytes(), b'z')

    EA_APP = 'C:\\\\Program Files\\\\Electronic Arts\\\\EA Desktop\\\\EA Desktop\\\\EALauncher.exe'

    def ea_prefix(self, tmp, client):
        compat = Path(tmp) / 'compat'
        (compat / 'pfx').mkdir(parents=True)
        (compat / 'pfx/user.reg').write_text('')
        reg = compat / 'pfx/system.reg'
        rows = ['WINE REGISTRY Version 2']
        for view in ('', 'Wow6432Node\\\\'):
            for key in ('Origin', 'Electronic Arts\\\\Origin', 'Electronic Arts\\\\EA Desktop'):
                rows += ['', '[Software\\\\%s%s] 1' % (view, key), '"ClientPath"="%s"' % client]
        reg.write_text('\n'.join(rows) + '\n')
        proton = Path(tmp) / 'proton'
        proton.write_text('')
        return compat, reg, proton

    def test_a_client_path_changed_by_the_ea_app_installer_is_imported_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, reg, proton = self.ea_prefix(tmp, self.EA_APP)
            own = store.reg_escape(store.EA_CLIENT)
            views = []

            def fake_run(cmd, **kwargs):
                views.append(cmd[5])
                reg.write_text(reg.read_text().replace(self.EA_APP, own))
                return subprocess.CompletedProcess(cmd, 0)

            sidecar = {'id': 'Origin.OFR.50.1', 'title': 'Game'}
            with patch.object(store.subprocess, 'run', fake_run):
                self.assertEqual('written', store.ea_registry(Path(tmp), sidecar, str(compat), str(proton)))
                self.assertEqual('ready', store.ea_registry(Path(tmp), sidecar, str(compat), str(proton)))
                reg.write_text(reg.read_text().replace(own, self.EA_APP))
                self.assertEqual('written', store.ea_registry(Path(tmp), sidecar, str(compat), str(proton)))
            self.assertEqual(['/reg:32', '/reg:64'] * 2, views)
            self.assertEqual({store.EA_CLIENT}, set(store.ea_client_paths(compat / 'pfx').values()))

    def test_a_steam_game_left_to_the_ea_app_gets_the_ea_apps_client_path_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, reg, proton = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
            client = self.EA_APP.replace('\\\\', '\\')
            kept = {key: client for key in store.ea_client_paths(compat / 'pfx')}
            self.assertEqual(6, len(kept))
            (compat / 'pfx' / store.EA_OTHER_CLIENT).write_text(json.dumps(kept))
            env = {'STEAM_COMPAT_DATA_PATH': str(compat), 'DD_STORE_PROTON': str(proton)}
            with patch.dict('os.environ', env), patch.object(store, 'settle_registry', return_value=True), \
                    patch.object(store, 'repair_waits', return_value=False), patch.object(store, 'prepare_steam_ea', return_value=0):
                self.assertEqual(0, store.main(['steam2ea://launchgame/1233570']))
            self.assertEqual(kept, store.ea_client_paths(compat / 'pfx'))
            self.assertFalse((compat / 'pfx' / store.EA_OTHER_CLIENT).exists())

    def test_a_direct_start_of_the_game_gives_the_kept_client_path_back_without_waiting(self):
        for busy in (False, True):
            with self.subTest(busy=busy), tempfile.TemporaryDirectory() as tmp:
                compat, _, _ = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
                pfx = compat / 'pfx'
                before = store.ea_client_paths(pfx)
                kept = {key: 'C:\\EA.exe' for key in before}
                (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps(kept))
                with patch.dict('os.environ', {'STEAM_COMPAT_DATA_PATH': str(compat)}), \
                        patch.object(store, 'check_registry', return_value=True), \
                        patch.object(store, 'repair_waits', return_value=False), \
                        patch.object(store, 'wait_for_server', return_value=not busy) as waited:
                    self.assertEqual(0, store.main(['/games/plain/game.exe']))
                waited.assert_called_once_with(pfx, 0)
                self.assertEqual(before if busy else kept, store.ea_client_paths(pfx))
                self.assertEqual(kept if busy else {}, store.ea_kept_clients(pfx))

    def test_a_direct_start_repairs_the_registry_before_it_decides_on_the_client_path(self):
        for repaired in (False, True):
            with self.subTest(repaired=repaired), tempfile.TemporaryDirectory() as tmp:
                compat, reg, _ = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
                pfx = compat / 'pfx'
                kept = {key: 'C:\\Kept.exe' for key in store.ea_client_paths(pfx)}
                (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps(kept))
                program = pfx / 'drive_c/Installed.exe'
                program.parent.mkdir(parents=True)
                program.write_text('')

                def repair(compat_data, proton):
                    reg.write_text(reg.read_text().replace(store.reg_escape(store.EA_CLIENT), 'C:\\\\Installed.exe'))
                    return repaired

                with patch.dict('os.environ', {'STEAM_COMPAT_DATA_PATH': str(compat)}), \
                        patch.object(store, 'check_registry', side_effect=repair), \
                        patch.object(store, 'repair_waits', return_value=False):
                    self.assertEqual(0, store.main(['/games/plain/game.exe']))
                self.assertEqual({'C:\\Installed.exe'}, set(store.ea_client_paths(pfx).values()))
                self.assertEqual({} if repaired else kept, store.ea_kept_clients(pfx))

    def test_a_missing_client_path_never_replaces_a_kept_one_that_is_installed(self):
        older, newer = 'C:\\Older\\EALauncher.exe', 'C:\\Newer\\EALauncher.exe'
        for installed, expected in ((('Newer',), newer), (('Older', 'Newer'), older), ((), older)):
            with self.subTest(installed=installed), tempfile.TemporaryDirectory() as tmp:
                compat, reg, proton = self.ea_prefix(tmp, store.reg_escape(older))
                pfx = compat / 'pfx'
                (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps({key: newer for key in store.ea_client_paths(pfx)}))
                for name in installed:
                    program = pfx / 'drive_c' / name / 'EALauncher.exe'
                    program.parent.mkdir(parents=True)
                    program.write_text('')

                def fake_run(cmd, **kwargs):
                    reg.write_text(reg.read_text().replace(store.reg_escape(older), store.reg_escape(store.EA_CLIENT)))
                    return subprocess.CompletedProcess(cmd, 0)

                with patch.object(store.subprocess, 'run', fake_run):
                    self.assertEqual('written', store.ea_registry(Path(tmp), {'id': 'Origin.OFR.50.1', 'title': 'Game'}, str(compat), str(proton)))
                self.assertEqual({expected}, set(store.ea_kept_clients(pfx).values()))

    def test_a_client_path_lost_in_a_registry_repair_comes_back_while_the_ea_app_is_installed(self):
        for installed in (True, False):
            with self.subTest(installed=installed), tempfile.TemporaryDirectory() as tmp:
                compat, reg, _ = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
                pfx = compat / 'pfx'
                client = self.EA_APP.replace('\\\\', '\\')
                kept = {key: client for key in store.ea_client_paths(pfx)}
                (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps(kept))
                reg.write_text('WINE REGISTRY Version 2\n')
                if installed:
                    program = pfx / 'drive_c' / client.split('\\', 1)[1].replace('\\', '/')
                    program.parent.mkdir(parents=True)
                    program.write_text('')
                with patch.object(store, 'repair_waits', return_value=False):
                    store.ea_give_back_client(str(compat))
                self.assertEqual(kept if installed else {}, store.ea_client_paths(pfx))
                self.assertFalse((pfx / store.EA_OTHER_CLIENT).exists())

    def test_a_lost_client_path_comes_back_when_the_ea_app_only_has_its_versioned_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, reg, _ = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
            pfx = compat / 'pfx'
            client = self.EA_APP.replace('\\\\', '\\')
            kept = {key: client for key in store.ea_client_paths(pfx)}
            (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps(kept))
            reg.write_text('WINE REGISTRY Version 2\n')
            inner = pfx / store.EA_DESKTOP_PARENT / '13.500.0.1/EA Desktop'
            inner.mkdir(parents=True)
            for program in ('EADesktop.exe', 'EALauncher.exe'):
                (inner / program).write_text('')
            with patch.object(store, 'repair_waits', return_value=False):
                store.ea_give_back_client(str(compat))
            self.assertEqual(kept, store.ea_client_paths(pfx))
            store.repair_ea_desktop_dir(str(compat))
            self.assertTrue(store.ea_client_installed(pfx, client))
            self.assertTrue((pfx / store.EA_DESKTOP_PARENT / 'EA Desktop/EALauncher.exe').is_file())

    def test_a_lowercase_client_path_is_found_in_the_versioned_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            pfx = Path(tmp)
            inner = pfx / store.EA_DESKTOP_PARENT / '13.500.0.1/EA Desktop'
            inner.mkdir(parents=True)
            for program in ('EADesktop.exe', 'EALauncher.exe'):
                (inner / program).write_text('')
            client = self.EA_APP.replace('\\\\', '\\').lower()
            self.assertTrue(store.ea_client_installed(pfx, client.replace('eadesktop.exe', 'ealauncher.exe')))
            self.assertFalse(store.ea_client_installed(pfx, client.rpartition('\\')[0] + '\\missing.exe'))

    def test_a_client_path_outside_ascii_goes_back_as_it_was(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, reg, _ = self.ea_prefix(tmp, 'C:\\\\EA\\x00e9\\\\EALauncher.exe')
            pfx = compat / 'pfx'
            before, kept = reg.read_text(), store.ea_client_paths(pfx)
            self.assertEqual({'C:\\EA\u00e9\\EALauncher.exe'}, set(kept.values()))
            (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps(kept))
            reg.write_text(before.replace('C:\\\\EA\\x00e9\\\\EALauncher.exe', store.reg_escape(store.EA_CLIENT)))
            with patch.object(store, 'repair_waits', return_value=False):
                store.ea_give_back_client(str(compat))
            self.assertEqual(kept, store.ea_client_paths(pfx))
            self.assertEqual(6, reg.read_text().count('"ClientPath"="C:\\\\EA\\x00e9\\\\EALauncher.exe"'))

    def test_a_written_value_outside_ascii_is_found_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, reg, _ = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
            key = next(iter(store.ea_client_paths(reg.parent)))
            path = 'C:\\Jeux \u00e9\\\U0001f3ae\\"EA".exe'
            with patch.object(store, 'repair_waits', return_value=False):
                self.assertTrue(store.set_value(reg, key, 'ClientPath', path))
            self.assertIn('\\xd83c\\xdfae', reg.read_text())
            self.assertEqual(path, store.ea_client_paths(reg.parent)[key])
            self.assertTrue(store.has_value(reg, key, 'ClientPath', path))
            self.assertFalse(store.has_value(reg, key, 'ClientPath', path + 'x'))
            reg.write_text(reg.read_text() + '\n%s\n"ClientPath"="C:\\\\\u00e9"\n' % key)
            self.assertTrue(store.has_value(reg, key, 'ClientPath', 'C:\\\u00e9'))

    def test_an_older_client_path_brought_back_by_a_registry_repair_gives_way_to_the_kept_one(self):
        for older_installed in (False, True):
            with self.subTest(older_installed=older_installed), tempfile.TemporaryDirectory() as tmp:
                older = 'C:\\Older\\EALauncher.exe'
                compat, _, _ = self.ea_prefix(tmp, store.reg_escape(older))
                pfx = compat / 'pfx'
                newer = 'C:\\Newer\\EALauncher.exe'
                before = store.ea_client_paths(pfx)
                (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps({key: newer for key in before}))
                for name in ('Newer',) + (('Older',) if older_installed else ()):
                    program = pfx / 'drive_c' / name / 'EALauncher.exe'
                    program.parent.mkdir(parents=True)
                    program.write_text('')
                with patch.object(store, 'repair_waits', return_value=False):
                    store.ea_give_back_client(str(compat))
                self.assertEqual({older if older_installed else newer}, set(store.ea_client_paths(pfx).values()))
                self.assertFalse((pfx / store.EA_OTHER_CLIENT).exists())

    def test_a_client_path_that_cannot_be_written_keeps_the_record_and_the_others_are_tried(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, _, _ = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
            pfx = compat / 'pfx'
            kept = {key: 'C:\\EA.exe' for key in store.ea_client_paths(pfx)}
            (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps(kept))
            results = [OSError('no space')] + [True] * 5
            with patch.object(store, 'set_value', side_effect=results) as written:
                store.ea_give_back_client(str(compat))
            self.assertEqual(6, written.call_count)
            self.assertEqual(kept, store.ea_kept_clients(pfx))
            with patch.object(store, 'ea_client_paths', side_effect=OSError('unreadable')):
                store.ea_give_back_client(str(compat))
            self.assertEqual(kept, store.ea_kept_clients(pfx))

    def test_a_missing_client_path_is_imported_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, reg, proton = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
            whole = reg.read_text()
            runs = []

            def fake_run(cmd, **kwargs):
                runs.append(cmd[5])
                reg.write_text(whole)
                return subprocess.CompletedProcess(cmd, 0)

            sidecar = {'id': 'Origin.OFR.50.1', 'title': 'Game'}
            with patch.object(store.subprocess, 'run', fake_run):
                self.assertEqual('written', store.ea_registry(Path(tmp), sidecar, str(compat), str(proton)))
                self.assertEqual('ready', store.ea_registry(Path(tmp), sidecar, str(compat), str(proton)))
                reg.write_text(whole.rpartition('"ClientPath"')[0])
                self.assertEqual('written', store.ea_registry(Path(tmp), sidecar, str(compat), str(proton)))
            self.assertEqual(4, len(runs))

    def test_a_kept_client_path_matches_its_registry_key_in_any_case(self):
        older, newer = 'C:\\Older\\EALauncher.exe', 'C:\\Newer\\EALauncher.exe'
        for ours in (False, True):
            with self.subTest(ours=ours), tempfile.TemporaryDirectory() as tmp:
                compat, reg, proton = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT if ours else newer))
                pfx = compat / 'pfx'
                (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps({key: older for key in store.ea_client_paths(pfx)}))
                reg.write_text(reg.read_text().replace('[Software', '[SOFTWARE').replace('Origin]', 'ORIGIN]'))
                keys = set(store.ea_client_paths(pfx))
                for name in ('Older', 'Newer'):
                    program = pfx / 'drive_c' / name / 'EALauncher.exe'
                    program.parent.mkdir(parents=True)
                    program.write_text('')
                self.assertEqual(keys, set(store.ea_kept_clients(pfx)))
                with patch.object(store, 'repair_waits', return_value=False):
                    store.ea_give_back_client(str(compat))
                self.assertEqual({key: older if ours else newer for key in keys}, store.ea_client_paths(pfx))
                self.assertEqual(keys, {row[:row.rfind(']') + 1] for row in reg.read_text().splitlines() if row.startswith('[')})

    def test_the_client_path_is_not_given_back_while_another_launch_imports_its_own(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, reg, proton = self.ea_prefix(tmp, self.EA_APP)
            pfx = compat / 'pfx'
            before = store.ea_client_paths(pfx)
            seen = []

            def fake_run(cmd, **kwargs):
                store.ea_give_back_client(str(compat), wait=0)
                seen.append(store.ea_kept_clients(pfx))
                reg.write_text(reg.read_text().replace(self.EA_APP, store.reg_escape(store.EA_CLIENT)))
                return subprocess.CompletedProcess(cmd, 0)

            with patch.object(store.subprocess, 'run', fake_run), patch.object(store, 'repair_waits', return_value=False):
                self.assertEqual('written', store.ea_registry(Path(tmp), {'id': 'Origin.OFR.50.1', 'title': 'Game'}, str(compat), str(proton)))
                self.assertEqual([before, before], seen)
                store.ea_give_back_client(str(compat), wait=0)
            self.assertEqual(before, store.ea_client_paths(pfx))

    def test_a_direct_start_links_the_versioned_folder_the_client_path_needs(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, _, _ = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
            pfx = compat / 'pfx'
            client = self.EA_APP.replace('\\\\', '\\')
            (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps({key: client for key in store.ea_client_paths(pfx)}))
            inner = pfx / store.EA_DESKTOP_PARENT / '13.500.0.1/EA Desktop'
            inner.mkdir(parents=True)
            for program in ('EADesktop.exe', 'EALauncher.exe'):
                (inner / program).write_text('')
            with patch.dict('os.environ', {'STEAM_COMPAT_DATA_PATH': str(compat)}), \
                    patch.object(store, 'check_registry', return_value=True), patch.object(store, 'repair_waits', return_value=False):
                self.assertEqual(0, store.main(['/games/plain/game.exe']))
            self.assertEqual({client}, set(store.ea_client_paths(pfx).values()))
            self.assertTrue((pfx / 'drive_c' / client.split('\\', 1)[1].replace('\\', '/')).is_file())

    def test_a_direct_start_tries_the_folder_again_after_a_full_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, _, _ = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
            pfx = compat / 'pfx'
            client = self.EA_APP.replace('\\\\', '\\')
            (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps({key: client for key in store.ea_client_paths(pfx)}))
            inner = pfx / store.EA_DESKTOP_PARENT / '13.500.0.1/EA Desktop'
            inner.mkdir(parents=True)
            for program in ('EADesktop.exe', 'EALauncher.exe'):
                (inner / program).write_text('')
            real = tempfile.mkstemp

            def full(*args, **kwargs):
                if kwargs.get('suffix') == '.dd-new':
                    raise OSError(errno.ENOSPC, 'full')
                return real(*args, **kwargs)

            def start():
                self.assertEqual(0, store.main(['/games/plain/game.exe']))

            with patch.dict('os.environ', {'STEAM_COMPAT_DATA_PATH': str(compat)}), \
                    patch.object(store.os, 'symlink', side_effect=OSError(errno.EPERM, 'no links')), \
                    patch.object(store, 'check_registry', return_value=True), patch.object(store, 'repair_waits', return_value=False):
                with patch.object(store.tempfile, 'mkstemp', side_effect=full):
                    start()
                    start()
                self.assertEqual({client}, set(store.ea_client_paths(pfx).values()))
                self.assertTrue((pfx / store.EA_OTHER_CLIENT).is_file())
                start()
                self.assertEqual({client.replace('\\EA Desktop\\EA Desktop\\', '\\EA Desktop\\13.500.0.1\\EA Desktop\\')},
                                 set(store.ea_client_paths(pfx).values()))
                start()
                self.assertFalse((pfx / store.EA_OTHER_CLIENT).exists())

    def test_the_kept_client_paths_stay_until_all_of_them_are_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, _, _ = self.ea_prefix(tmp, store.reg_escape(store.EA_CLIENT))
            pfx = compat / 'pfx'
            kept = {key: 'C:\\EA.exe' for key in store.ea_client_paths(pfx)}
            (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps(kept))
            with patch.object(store, 'wait_for_server', return_value=False):
                store.ea_give_back_client(str(compat))
            self.assertEqual(kept, store.ea_kept_clients(pfx))
            with patch.object(store, 'repair_waits', return_value=True):
                store.ea_give_back_client(str(compat))
            self.assertEqual(kept, store.ea_kept_clients(pfx))
            with patch.object(store, 'repair_waits', return_value=False):
                store.ea_give_back_client(str(compat))
            self.assertEqual(kept, store.ea_client_paths(pfx))
            self.assertEqual({}, store.ea_kept_clients(pfx))

    def test_a_failed_save_keeps_the_client_paths_saved_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, reg, proton = self.ea_prefix(tmp, self.EA_APP)
            pfx = compat / 'pfx'
            saved = {'[Software\\\\Origin]': 'C:\\Old.exe'}
            (pfx / store.EA_OTHER_CLIENT).write_text(json.dumps(saved))
            before = reg.read_text()
            with patch.object(store.os, 'replace', side_effect=OSError('no space')), \
                    patch.object(store.subprocess, 'run', lambda *a, **k: self.fail('nothing is imported')):
                self.assertEqual('import-failed', store.ea_registry(Path(tmp), {'id': 'Origin.OFR.50.1'}, str(compat), str(proton)))
            self.assertEqual(saved, store.ea_kept_clients(pfx))
            self.assertEqual([store.EA_OTHER_CLIENT], [p.name for p in pfx.iterdir() if p.name.startswith(store.EA_OTHER_CLIENT)])
            self.assertEqual(before, reg.read_text())

    def test_the_ea_apps_client_path_stays_while_nobody_is_signed_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat, reg, proton = self.ea_prefix(tmp, self.EA_APP)
            before = reg.read_text()
            with patch.dict('os.environ', {'DD_STORE_PROTON': str(proton)}), \
                    patch.object(store.subprocess, 'run', lambda *a, **k: self.fail('nothing is imported')), \
                    patch.object(store, 'ea_hardware', return_value=({}, 'cached')), patch.object(store, 'ea_touchup', return_value='none'), \
                    patch.object(store, 'ask', return_value={'ok': False, 'reason': 'signed-out'}):
                store.prepare_ea(Path(tmp), {'id': 'Origin.OFR.50.1'}, str(compat), str(Path(tmp) / 'launch'), steam={'folder': tmp})
            self.assertEqual(before, reg.read_text())

    def test_setup_waits_for_an_unfinished_registry_repair_and_the_session_is_still_made(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat = Path(tmp) / 'compat'
            (compat / 'pfx').mkdir(parents=True)
            (compat / 'pfx/user.reg').write_text('')
            refuse = lambda *a, **k: self.fail('the registry is not repaired yet')
            with patch.object(store, 'ask', return_value={'ok': True, 'licenses': []}), patch.object(store, 'ea_registry', refuse), \
                    patch.object(store, 'ea_touchup', refuse), patch.object(store, 'ea_hardware', return_value=({}, 'cached')):
                answer = store.prepare_ea(Path(tmp), {'id': 'Origin.OFR.1'}, str(compat), str(Path(tmp) / 'launch'), settled=False)
            self.assertTrue(answer['ok'])

    def test_a_steam_launch_passes_on_that_the_registry_needs_a_repair(self):
        with patch.object(store, 'check_registry', return_value=False), patch.object(store, 'prepare_steam_ea', return_value=store.REPLACED) as prepare:
            self.assertEqual(store.REPLACED, store.main(['steam2ea://launchgame/1233570']))
        self.assertIs(False, prepare.call_args.args[-1])

    def test_an_incomplete_cached_probe_is_probed_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            pfx = Path(tmp) / 'pfx'
            pfx.mkdir()
            partial = {key: 'x' for key in store.EA_PROBE_FIELDS if key != 'osInstallDate'}
            (pfx / store.EA_HARDWARE).write_text(json.dumps(partial))
            self.assertFalse(store.probe_complete(partial))
            self.assertEqual(store.ea_hardware(tmp, ''), ({}, 'no-proton'))
            whole = dict(partial, osInstallDate='20261108')
            (pfx / store.EA_HARDWARE).write_text(json.dumps(whole))
            self.assertEqual(store.ea_hardware(tmp, ''), (whole, 'cached'))

    def touchup_setup(self, tmp):
        folder = Path(tmp) / 'game'
        (folder / 'Touchup').mkdir(parents=True)
        (folder / 'Touchup/touchup.exe').write_text('')
        compat = Path(tmp) / 'compat'
        (compat / 'pfx').mkdir(parents=True)
        proton = Path(tmp) / 'proton'
        proton.write_text('')
        sidecar = {'id': 'Origin.OFR.1', 'installVersion': '1', 'installedAt': 'now', 'extra': {'touchup': 'Touchup/touchup.exe'}}
        return folder, sidecar, str(compat), str(proton)

    def test_a_failed_touchup_is_retried_and_a_successful_one_is_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, sidecar, compat, proton = self.touchup_setup(tmp)
            codes = iter([3, 124, 0])
            calls = []

            def fake_run(cmd, _cwd, output, _timeout):
                calls.append(cmd)
                output.write(b'PhysX failed\n')
                return next(codes)

            logged = []
            with patch.object(store, 'run_in_group', fake_run), patch.object(store, 'log', logged.append):
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'exit-3')
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'exit-124')
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'ok')
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'done')
            self.assertEqual(len(calls), 3)
            self.assertIn('touchup: PhysX failed', logged)

    def test_a_timed_out_touchup_is_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, sidecar, compat, proton = self.touchup_setup(tmp)
            calls = []

            def fake_run(cmd, _cwd, output, _timeout):
                calls.append(cmd)
                output.write(b'still running\n')
                if len(calls) == 1:
                    raise subprocess.TimeoutExpired(cmd, 1)
                return 0

            logged = []
            marker = list((Path(compat) / 'pfx').glob('.droiddeck-ea-touchup-*'))
            with patch.object(store, 'run_in_group', fake_run), patch.object(store, 'log', logged.append):
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'timeout')
                self.assertIn('touchup: still running', logged)
                self.assertEqual(list((Path(compat) / 'pfx').glob('.droiddeck-ea-touchup-*')), marker)
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'ok')
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'done')
            self.assertEqual(len(calls), 2)

    def test_only_the_tail_of_a_long_touchup_output_is_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, sidecar, compat, proton = self.touchup_setup(tmp)

            def fake_run(cmd, _cwd, output, _timeout):
                output.write(b''.join(b'line %d\n' % i for i in range(100000)))
                return 0

            logged = []
            with patch.object(store, 'run_in_group', fake_run), patch.object(store, 'log', logged.append):
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'ok')
            self.assertEqual(len(logged), 200)
            self.assertEqual(logged[-1], 'touchup: line 99999')

    def test_touchup_runs_and_is_marked_when_its_output_cannot_be_captured(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, sidecar, compat, proton = self.touchup_setup(tmp)
            seen = []

            def fake_run(cmd, _cwd, output, _timeout):
                seen.append(output)
                return 0

            def no_space(*a, **k):
                raise OSError('no space')

            with patch.object(store, 'run_in_group', fake_run), patch.object(store.tempfile, 'TemporaryFile', no_space):
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'ok')
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'done')
            self.assertEqual(seen, [subprocess.DEVNULL])

    def test_touchup_result_survives_an_unreadable_output_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, sidecar, compat, proton = self.touchup_setup(tmp)

            class Broken:
                def seek(self, *a):
                    raise OSError('io')

                def close(self):
                    pass

            with patch.object(store, 'run_in_group', lambda *_args: 0), \
                    patch.object(store.tempfile, 'TemporaryFile', Broken):
                self.assertEqual(store.ea_touchup(folder, sidecar, compat, proton), 'ok')

    @unittest.skipUnless(os.path.isdir('/tmp'), 'needs /tmp')
    def test_hardware_probe_uses_guest_tmp_when_tmpdir_is_an_android_rootfs_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat = Path(tmp) / 'compat'
            (compat / 'pfx').mkdir(parents=True)
            proton = Path(tmp) / 'proton'
            proton.write_text('')
            android_tmp = Path(tmp) / 'data/data/com.droiddeck.launcher/files/linuxfs/tmp'
            android_tmp.mkdir(parents=True)
            seen = []
            cpuid_raw = bytes.fromhex(
                '1600000047656e756e74656c696e654961060a00000805000f23d882fffb8b27'
                '436f727465782d41353230' + '00' * 37
            )

            def fake_run(cmd, **kwargs):
                seen.append(cmd)
                bat_win = cmd[5]
                self.assertTrue(bat_win.startswith('Z:\\tmp\\droiddeck-ea-'), bat_win)
                self.assertTrue(bat_win.endswith('\\probe.bat'), bat_win)
                bat = Path(bat_win[2:].replace('\\', '/'))
                script = bat.read_text()
                self.assertNotIn(str(android_tmp).replace('/', '\\'), script)
                self.assertIn('Z:\\tmp\\droiddeck-ea-', script)
                for key, _, _ in store.EA_WMI:
                    (bat.parent / (key + '.txt')).write_text('Header\r\nvalue-%s\r\n' % key)
                (bat.parent / 'volume.txt').write_text('Volume Serial Number is 1234-ABCD\r\n')
                (bat.parent / 'hostname.txt').write_text('droiddeck\r\n')
                (bat.parent / 'cpuid.bin').write_bytes(cpuid_raw)
                return subprocess.CompletedProcess(cmd, 0)

            env = {
                'TMPDIR': str(android_tmp),
                'DDNATV_ROOT': str(Path(tmp) / 'data/user/0/com.droiddeck.launcher/files/linuxfs'),
                'DD_STORE_PROTON': str(proton),
            }
            with patch.dict(os.environ, env), patch.object(store.tempfile, 'tempdir', None), \
                    patch.object(store.subprocess, 'run', fake_run):
                values, status = store.ea_hardware(str(compat), str(proton))
            self.assertEqual(status, 'probed')
            self.assertEqual(len(seen), 1)
            self.assertTrue(store.probe_complete(values))
            self.assertEqual(values['volumeSerial'], '1234abcd')
            self.assertEqual(values['hostname'], 'droiddeck')
            self.assertTrue((compat / 'pfx' / store.EA_HARDWARE).is_file())

    @unittest.skipUnless(os.path.isdir('/tmp'), 'needs /tmp')
    def test_ea_registry_import_uses_guest_tmp_when_tmpdir_is_an_android_rootfs_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat = Path(tmp) / 'compat'
            (compat / 'pfx').mkdir(parents=True)
            proton = Path(tmp) / 'proton'
            proton.write_text('')
            folder = Path(tmp) / 'game'
            folder.mkdir()
            android_tmp = Path(tmp) / 'data/data/com.droiddeck.launcher/files/linuxfs/tmp'
            android_tmp.mkdir(parents=True)
            seen = []

            def fake_run(cmd, **kwargs):
                seen.append(cmd)
                reg_win = cmd[4]
                self.assertTrue(reg_win.startswith('Z:\\tmp\\droiddeck-ea-'), reg_win)
                self.assertTrue(reg_win.endswith('\\registry.reg'), reg_win)
                raw = Path(reg_win[2:].replace('\\', '/')).read_bytes()
                self.assertTrue(raw.startswith(b'\xff\xfe'))
                self.assertIn('Windows Registry Editor Version 5.00', raw[2:].decode('utf-16-le'))
                return subprocess.CompletedProcess(cmd, 0)

            env = {
                'TMPDIR': str(android_tmp),
                'DDNATV_ROOT': str(Path(tmp) / 'data/user/0/com.droiddeck.launcher/files/linuxfs'),
                'DD_STORE_PROTON': str(proton),
            }
            sidecar = {'id': 'Origin.OFR.50.0002732', 'title': 'FIFA 19'}
            with patch.dict(os.environ, env), patch.object(store.tempfile, 'tempdir', None), \
                    patch.object(store.subprocess, 'run', fake_run):
                status = store.ea_registry(folder, sidecar, str(compat), str(proton))
            self.assertEqual(status, 'written')
            self.assertEqual([cmd[5] for cmd in seen], ['/reg:32', '/reg:64'])

    def test_guest_tempdir_falls_back_when_tmp_is_missing(self):
        with patch.object(store.os.path, 'isdir', return_value=False), \
                patch.object(store.tempfile, 'TemporaryDirectory', return_value='ctx') as make:
            self.assertEqual(store.guest_tempdir('droiddeck-ea-'), 'ctx')
        make.assert_called_once_with(prefix='droiddeck-ea-', dir=None)


if __name__ == '__main__':
    unittest.main()
