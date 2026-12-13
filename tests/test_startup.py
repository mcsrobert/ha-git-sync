"""What check writes about a configuration, judged the way the sidecar compares two deploys."""
import datetime
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from ha_git_sync import sidecar
from ha_git_sync.layout import STARTUP
from ha_git_sync.startup import startup

DEFAULTS = {'homeassistant', 'logger', 'input_boolean', 'automation', 'sensor', 'notify', 'frontend'}


class StartupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.custom = self.tmp / 'custom_components'
        self.core = self.tmp / 'components'
        for name in ('automation', 'input_boolean', 'template', 'rest', 'notify', 'smtp', 'scene'):
            self.integration(self.core, name, 'reload:\n  fields: {}\n')
        for name in ('logger', 'sensor', 'frontend', 'lovelace', 'homeassistant', 'http', 'recorder', 'lifx_cloud'):
            self.integration(self.core, name, 'other:\n')
        self.integration(self.core, 'default_config', dependencies=['history', 'missing'])
        self.integration(self.core, 'history', dependencies=['recorder', 'http'])

    def integration(self, folder, name, services=None, dependencies=None):
        (folder / name).mkdir(parents=True, exist_ok=True)
        if services is not None:
            (folder / name / 'services.yaml').write_text(services)
        if dependencies is not None:
            (folder / name / 'manifest.json').write_text(json.dumps({'domain': name, 'dependencies': dependencies}))

    def lines(self, config):
        return startup(config, (self.custom, self.core), DEFAULTS)

    def changed(self, before, after):
        """What the sidecar restarts for, from the files check writes for before and after."""
        trees = []
        for config in (before, after):
            tree = self.tmp / f'tree{len(trees)}'
            tree.mkdir(exist_ok=True)
            (tree / STARTUP).write_text(''.join(f'{line}\n' for line in self.lines(config)))
            trees.append(sidecar.startup(tree))
        return sorted(sidecar.needs_restart(*trees))

    def test_lists_the_integrations_home_assistant_loads(self):
        lines = dict(line.split(' ') for line in self.lines({'default_config': {}, 'logger': {'default': 'info'}}))
        self.assertEqual(sorted(lines), ['automation', 'default_config', 'frontend', 'history', 'homeassistant', 'http',
                                         'input_boolean', 'logger', 'missing', 'notify', 'recorder', 'sensor'])
        self.assertEqual(sorted(name for name, value in lines.items() if value == '-'),
                         ['automation', 'input_boolean'], 'notify is left out of reload_all')

    def test_a_restart_applies_integrations_without_reload(self):
        self.assertEqual(self.changed({'logger': {'default': 'info'}, 'automation': [{'id': 'a'}]},
                                      {'logger': {'default': 'debug'}, 'automation': [{'id': 'b'}]}), ['logger'])
        self.assertEqual(self.changed({'logger': {'default': 'info'}}, {}), ['logger'])

    def test_reloads_configuration_for_an_integration_home_assistant_already_loaded(self):
        self.assertEqual(self.changed({}, {'input_boolean': {'guest': {}}, 'logger': {}}), [])
        self.assertEqual(self.changed({'default_config': {}}, {'default_config': {}, 'recorder': {}}), [])

    def test_restarts_to_load_an_integration_and_reloads_to_drop_one(self):
        self.assertEqual(self.changed({}, {'template': [{'sensor': []}]}), ['template'])
        self.assertEqual(self.changed({}, {'default_config': {}}),
                         ['default_config', 'history', 'http', 'missing', 'recorder'])
        self.assertEqual(self.changed({'template': [{'sensor': []}]}, {}), [])
        self.assertEqual(self.changed({'http': {'server_port': 1}}, {}), ['http'])
        self.assertEqual(self.changed({'prometheus': {}}, {}), ['prometheus'], 'kept an integration without reload')
        self.assertEqual(self.changed({'default_config': {}}, {}),
                         ['default_config', 'history', 'http', 'missing', 'recorder'])

    def test_platforms_reload_with_their_integration(self):
        before = {'template': [], 'sensor': [{'platform': 'template', 'x': 1}, {'platform': 'other', 'x': 1}]}
        self.assertEqual(self.changed(before, {'template': [],
                                               'sensor': [{'platform': 'template', 'x': 2},
                                                          {'platform': 'other', 'x': 1}]}), [])
        self.assertEqual(self.changed(before, {'template': [],
                                               'sensor': [{'platform': 'template', 'x': 1},
                                                          {'platform': 'other', 'x': 2}]}), ['sensor.other'])
        self.assertEqual(self.changed(before, {**before, 'sensor 2': [{'platform': 'rest'}]}), ['rest'])

    def test_reads_labelled_keys_and_packages_as_their_domain(self):
        packages = {'homeassistant': {'packages': {'p': {'automation': [{'id': 'b'}], 'logger': {'default': 'x'}}}}}
        self.assertEqual(self.changed({'automation': [{'id': 'a'}], 'logger': {}},
                                      {'automation': [{'id': 'a'}], 'automation extra': [{'id': 'c'}],
                                       'logger': {}, **packages}), ['logger'])

    def test_partial_reloads_of_core_frontend_and_dashboards(self):
        before = {'homeassistant': {'latitude': 1, 'customize': {}}, 'frontend': {'themes': {}},
                  'lovelace': {'resource_mode': 'yaml', 'resources': [], 'dashboards': {}}}
        reloaded = {'homeassistant': {'latitude': 2, 'customize': {'a': {}}, 'packages': {}},
                    'frontend': {'themes': {'dark': {}}},
                    'lovelace': {'resource_mode': 'yaml', 'resources': [{'url': '/x'}], 'dashboards': {}}}
        self.assertEqual(self.changed(before, reloaded), [])
        restarted = {'homeassistant': {'latitude': 1, 'customize': {}, 'auth_providers': []},
                     'frontend': {'themes': {}, 'extra_module_url': ['/x']},
                     'lovelace': {'resource_mode': 'yaml', 'resources': [], 'dashboards': {'dash-a': {}}}}
        self.assertEqual(self.changed(before, restarted), ['frontend', 'homeassistant', 'lovelace'])

    def test_a_domain_reload_leaves_other_platforms_to_their_integration(self):
        own = {'scene': [{'name': 'a', 'entities': {}}, {'platform': 'homeassistant', 'name': 'b'}]}
        self.assertEqual(self.changed(own, {'scene': [{'name': 'a', 'entities': {'light.x': 'on'}},
                                                      {'platform': 'homeassistant', 'name': 'c'}]}), [])
        lifx = {'scene': [*own['scene'], {'platform': 'lifx_cloud', 'token': 'x'}]}
        self.assertEqual(self.changed(own, lifx), ['lifx_cloud', 'scene.lifx_cloud'])
        self.assertEqual(self.changed(lifx, {'scene': [*own['scene'], {'platform': 'lifx_cloud', 'token': 'y'}]}),
                         ['scene.lifx_cloud'])
        self.assertEqual(self.changed({**own, 'template': []}, {'scene': [*own['scene'], {'platform': 'template'}],
                                                                'template': []}), [])

    def test_ignores_the_order_of_sections_and_platform_entries(self):
        first = {'platform': 'other', 'x': 1}
        second = {'platform': 'other', 'x': 2}
        self.assertEqual(self.changed({'sensor': [first, second], 'logger': {'default': 'info'}, 'http': {'a': 1}},
                                      {'http': {'a': 1}, 'sensor 2': [second], 'sensor': [first],
                                       'logger': {'default': 'info'}}), [])
        providers = [{'type': 'homeassistant'}, {'type': 'trusted_networks'}]
        self.assertEqual(self.changed({'homeassistant': {'auth_providers': providers}},
                                      {'homeassistant': {'auth_providers': providers[::-1]}}), ['homeassistant'])

    def test_notify_is_left_out_of_reload_all(self):
        before = {'smtp': {}, 'notify': [{'platform': 'smtp', 'x': 1}, {'name': 'group', 'services': []}]}
        self.assertEqual(self.changed(before, {'smtp': {}, 'notify': [{'platform': 'smtp', 'x': 2},
                                                                     {'name': 'group', 'services': []}]}), [])
        self.assertEqual(self.changed(before, {'smtp': {}, 'notify': [{'platform': 'smtp', 'x': 1},
                                                                     {'name': 'group', 'services': [1]}]}),
                         ['notify'])

    def test_custom_integrations_replace_core_ones(self):
        self.integration(self.custom, 'rest', 'other:\n')
        self.integration(self.custom, 'history', dependencies=[])
        self.assertEqual(self.changed({'rest': {'a': 1}}, {'rest': {'a': 2}}), ['rest'])
        self.assertEqual(self.changed({}, {'history': {}}), ['history'])

    def test_unknown_integrations_and_odd_names_need_a_restart(self):
        self.assertEqual(self.changed({'missing': {'a': 1}, '../rest': {'a': 1}},
                                      {'missing': {'a': 2}, '../rest': {'a': 2}}), ['../rest', 'missing'])

    def test_hashes_what_the_yaml_loader_returns(self):
        class NodeStr(str):
            pass

        config = {'logger': {1: NodeStr('x'), 'when': datetime.date(2026, 1, 1), 'none': None}}
        self.assertEqual(self.lines(config), self.lines({'logger': {'1': 'x', 'when': '2026-01-01', 'none': None}}))
