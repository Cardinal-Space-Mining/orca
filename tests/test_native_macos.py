'''Native macOS support: ROS from a pixi environment for builds, the agent's
view of such a workspace, and per-run CPU / power accounting.'''

import importlib.util
import os
import subprocess
import tempfile
import types
from ctypes import sizeof as agent_sizeof
import unittest

from backend.core import PHOENIX_CONTAINER_SCRIPT, localDdsCommand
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


class MonitorDdsTest(unittest.TestCase):
    '''The bandwidth monitor's --local DDS settings: on a mac while the
    Phoenix container runs, the container link run.sh --canbus uses.'''

    def uri(self, root, platform):
        output = subprocess.run(
            ['bash', '-c', localDdsCommand(root, platform)
             + 'echo "$CYCLONEDDS_URI"'],
            capture_output=True, text=True, check=True).stdout
        return output.strip()

    def workspace(self, container_running):
        root = tempfile.mkdtemp()
        script = os.path.join(root, PHOENIX_CONTAINER_SCRIPT)
        os.makedirs(os.path.dirname(script))
        with open(script, 'w') as file:
            file.write('[ "$1" = dds-config ] || exit 2\n'
                       + ('echo /tmp/link.xml\n' if container_running
                          else 'exit 1\n'))
        return root

    def test_linux_uses_loopback(self):
        root = self.workspace(container_running=True)
        self.assertEqual(self.uri(root, 'linux'),
                         'file://%s/src/project/cyclonedds.xml' % root)

    def test_mac_without_the_container_uses_loopback(self):
        root = self.workspace(container_running=False)
        self.assertEqual(self.uri(root, 'macos'),
                         'file://%s/src/project/cyclonedds.xml' % root)

    def test_mac_with_the_container_uses_its_link(self):
        root = self.workspace(container_running=True)
        self.assertEqual(self.uri(root, 'macos'), 'file:///tmp/link.xml')

    def test_mac_without_the_script_uses_loopback(self):
        root = tempfile.mkdtemp()
        self.assertEqual(self.uri(root, 'macos'),
                         'file://%s/src/project/cyclonedds.xml' % root)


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


class TemperatureAndSmcTest(unittest.TestCase):

    def test_run_keeps_the_peak_temperature(self):
        usage = MachineUsage()
        for celsius in (48.0, 71.5, None, 60.0):
            usage.add({'cpu_percent': 5.0, 'temperature_c': celsius})
        self.assertEqual(usage.summary()['temperature_max_c'], 71.5)
        self.assertIsNone(MachineUsage().summary()['temperature_max_c'])

    def sensors(self, agent, values, keys):
        '''An SmcSensors over a fake SMC with these key values.'''
        sensors = agent.SmcSensors.__new__(agent.SmcSensors)
        sensors.lock = agent.threading.Lock()
        sensors.smc = types.SimpleNamespace(readFloat=values.get)
        sensors.temperature_keys = keys
        return sensors

    def test_smc_readings(self):
        # Values read on the robot mac (M4), plus a missing key and a
        # sensor reporting nonsense
        agent = loadAgent()
        values = {'PSTR': 2.23, 'Te05': 46.6, 'Tp01': 48.8, 'Tp0e': 48.4,
                  'Tp0b': -127.0}
        sensors = self.sensors(agent, values,
                               agent.SMC_CPU_TEMPERATURE_KEYS['M4'])
        self.assertAlmostEqual(sensors.systemWatts(), 2.23)
        self.assertEqual(sorted(sensors.cpuTemperatures()),
                         [46.6, 48.4, 48.8])
        agent.IS_MACOS = True
        self.assertAlmostEqual(agent.temperatureCelsius(sensors), 48.8)

    def test_without_an_smc_there_are_no_readings(self):
        agent = loadAgent()
        sensors = self.sensors(agent, {}, ())
        sensors.smc = None
        self.assertIsNone(sensors.systemWatts())
        self.assertEqual(sensors.cpuTemperatures(), [])

    def test_smc_structure_matches_the_c_layout(self):
        # SMCKeyData_t: result at 40, command (data8) at 42, data32 at 44,
        # bytes at 48, 80 bytes in all. Built without opening the SMC.
        layout = loadAgent().SmcKeyData
        self.assertEqual(agent_sizeof(layout), 80)
        self.assertEqual((layout.result.offset, layout.command.offset,
                          layout.data32.offset, layout.bytes.offset),
                         (40, 42, 44, 48))
