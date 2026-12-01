'''Native macOS support: ROS from a pixi environment for builds, the agent's
view of such a workspace, and per-run CPU / power accounting.'''

import importlib.util
import os
import tempfile
import types
import unittest

from backend.deploy import Deployer
from backend.runs import MachineUsage, Run


def loadAgent():
    path = os.path.join(os.path.dirname(__file__), '..', 'agent',
                        'orca_agent.py')
    spec = importlib.util.spec_from_file_location('orca_agent_native', path)
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)
    return agent


class BuildCommandTest(unittest.TestCase):

    def link(self, workspace):
        return types.SimpleNamespace(
            state={'workspace': workspace},
            machine=types.SimpleNamespace(label='machine'))

    def test_pixi_workspace_builds_without_opt_ros(self):
        deploy = Deployer.__new__(Deployer)
        argv = deploy.buildArgv(self.link({'ros_env': 'pixi'}),
                                {'robot_target': 'lance2'})
        self.assertEqual(argv[:2], ['bash', '-c'])
        self.assertNotIn('/opt/ros', argv[2])
        self.assertIn('./src/build.sh', argv[2])

    def test_system_workspace_sources_its_distro(self):
        deploy = Deployer.__new__(Deployer)
        argv = deploy.buildArgv(self.link(
            {'ros_env': 'system', 'ros_distro': 'lyrical'}), {})
        self.assertIn('source /opt/ros/lyrical/setup.bash', argv[2])


class RemoteRsyncTest(unittest.TestCase):
    '''A mac's own rsync (openrsync) refuses --info; Homebrew's GNU rsync
    is used there when the agent reports it.'''

    def options(self, info):
        deploy = Deployer.__new__(Deployer)
        return deploy.remoteRsyncOptions(types.SimpleNamespace(
            state={'info': info}))

    def test_linux_keeps_progress(self):
        self.assertEqual(self.options({'platform': 'linux'}),
                         ['--info=stats1,progress2'])

    def test_mac_with_homebrew_rsync(self):
        options = self.options({'platform': 'macos',
                                'gnu_rsync': '/opt/homebrew/bin/rsync'})
        self.assertIn('--rsync-path=/opt/homebrew/bin/rsync', options)
        self.assertIn('--info=stats1,progress2', options)

    def test_mac_with_openrsync_only(self):
        self.assertEqual(self.options({'platform': 'macos'}), ['--stats'])


class PixiStatusTest(unittest.TestCase):

    def test_manifest_matches_the_versioned_one(self):
        agent = loadAgent()
        with tempfile.TemporaryDirectory() as root:
            status = agent.pixiStatus(root)
            self.assertFalse(status['has_manifest'])
            self.assertIsNone(status['manifest_current'])
            os.makedirs(os.path.join(root, 'src', 'project', 'pixi'))
            for path in ('pixi.toml', 'src/project/pixi/pixi.toml'):
                with open(os.path.join(root, path), 'w') as file:
                    file.write('[workspace]\n')
            self.assertTrue(agent.pixiStatus(root)['manifest_current'])
            with open(os.path.join(root, 'pixi.toml'), 'a') as file:
                file.write('# changed\n')
            status = agent.pixiStatus(root)
            self.assertFalse(status['manifest_current'])
            self.assertFalse(status['has_environment'])
            check = agent.pixiCheck('~/ws', dict(status, binary='/pixi'))
            self.assertEqual(check[0], 'pixi')
            self.assertEqual(check[2], 'todo')

    def test_workspace_reports_its_ros_environment(self):
        agent = loadAgent()
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(agent.workspaceStatus(root)['ros_env'], 'system')
            open(os.path.join(root, 'pixi.toml'), 'w').close()
            self.assertEqual(agent.workspaceStatus(root)['ros_env'], 'pixi')


class UsageTest(unittest.TestCase):

    def test_means_and_low_power_mode(self):
        usage = MachineUsage()
        usage.add({'cpu_percent': 10.0,
                   'power': {'watts': 3.0, 'low_power_mode': True}})
        usage.add({'cpu_percent': 30.0,
                   'power': {'watts': 5.0, 'low_power_mode': True}})
        usage.add({'cpu_percent': None, 'power': None})
        summary = usage.summary()
        self.assertEqual(summary['num_samples'], 3)
        self.assertAlmostEqual(summary['cpu_percent_mean'], 20.0)
        self.assertAlmostEqual(summary['power_w_mean'], 4.0)
        self.assertTrue(summary['low_power_mode'])
        usage.add({'power': {'watts': None, 'low_power_mode': False}})
        self.assertIsNone(usage.summary()['low_power_mode'])

    def test_only_machines_running_the_launch_count(self):
        run = Run(types.SimpleNamespace(), 'id', 'label', 'scenario')
        run.processes = {
            'a': {'machine_id': 'mac', 'record': {'state': 'running'}},
            'b': {'machine_id': 'vm', 'record': {'state': 'exited'}},
        }
        stats = {'cpu_percent': 5.0, 'power': {'watts': 2.0}}
        run.onStats('mac', stats)
        run.onStats('vm', stats)
        run.onStats('laptop', stats)
        self.assertEqual(list(run.usage), ['mac'])
        deploy_run = Run(types.SimpleNamespace(), 'id2', 'deploy', None,
                         kind='deploy')
        deploy_run.processes = run.processes
        deploy_run.onStats('mac', stats)
        self.assertEqual(deploy_run.usage, {})


if __name__ == '__main__':
    unittest.main()
