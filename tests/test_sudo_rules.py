'''Reading sudo's rules: a command counts as allowed only when the rule that
decides it is NOPASSWD, not merely permitted by the "(ALL) ALL" admin rule.'''

import importlib.util
import os
import unittest


def loadAgent():
    path = os.path.join(os.path.dirname(__file__), '..', 'agent',
                        'orca_agent.py')
    spec = importlib.util.spec_from_file_location('orca_agent_sudo', path)
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)
    return agent


agent = loadAgent()

# The robot mac on 2026-12-02: the admin rule plus the power rule.
ROBOT_MAC = '''Matching Defaults entries for lance on lance-mac-mini:
    env_reset, env_keep+=BLOCKSIZE, lecture_file=/etc/sudo_lecture

User lance may run the following commands on lance-mac-mini:
    (ALL) ALL
    (root) NOPASSWD: /usr/bin/powermetrics, /usr/bin/pmset -a lowpowermode 0, /usr/bin/pmset -a lowpowermode 1
'''

# Every rule Orca's setup checklist installs, after Ubuntu's admin rule.
EVERY_FIX = '''User lance may run the following commands on robot-vm:
    (ALL : ALL) ALL
    (root) NOPASSWD: /usr/bin/slcand, /usr/bin/ip link *, /usr/sbin/ip link *, /usr/bin/pkill slcand
    (root) NOPASSWD: /usr/bin/systemctl reboot
    (root) NOPASSWD: /opt/homebrew/bin/qemu-system-aarch64, /opt/homebrew/bin/socat, /bin/kill, /opt/homebrew/bin/qemu-img
    (root) NOPASSWD: /usr/libexec/ApplicationFirewall/socketfilterfw --add /Users/lance/code/lance-ws/*, /usr/libexec/ApplicationFirewall/socketfilterfw --unblockapp /Users/lance/code/lance-ws/*
'''


class SudoRulesTest(unittest.TestCase):

    def allows(self, listing, argv):
        rules = agent.parseSudoRules(listing)
        original = agent.sudoRules
        agent.sudoRules = lambda: rules
        try:
            return agent.sudoAllows(argv)
        finally:
            agent.sudoRules = original

    def test_admin_rule_alone_needs_a_password(self):
        for argv in (['/opt/homebrew/bin/qemu-system-aarch64'],
                     ['/sbin/shutdown', '-r', 'now'],
                     ['/usr/bin/pmset', '-a', 'sleep', '0']):
            self.assertFalse(self.allows(ROBOT_MAC, argv), argv)

    def test_nopasswd_rule_after_the_admin_rule_wins(self):
        self.assertTrue(self.allows(ROBOT_MAC, ['/usr/bin/powermetrics']))
        self.assertTrue(self.allows(ROBOT_MAC, [
            '/usr/bin/powermetrics', '--samplers', 'cpu_power']))
        self.assertTrue(self.allows(ROBOT_MAC, [
            '/usr/bin/pmset', '-a', 'lowpowermode', '1']))

    def test_checklist_rules(self):
        allowed = [
            ['/usr/bin/slcand'],
            ['/usr/bin/ip', 'link', 'set', 'can0', 'up'],
            ['/usr/bin/pkill', 'slcand'],
            ['/usr/bin/systemctl', 'reboot'],
            ['/opt/homebrew/bin/qemu-system-aarch64'],
            ['/bin/kill'],
            ['/usr/libexec/ApplicationFirewall/socketfilterfw', '--add',
             '/Users/lance/code/lance-ws/build/robot/robot'],
        ]
        refused = [
            ['/usr/bin/systemctl', 'poweroff'],
            ['/usr/bin/pkill', 'sshd'],
            ['/usr/libexec/ApplicationFirewall/socketfilterfw', '--add',
             '/usr/bin/python3'],
            ['/usr/libexec/ApplicationFirewall/socketfilterfw',
             '--setglobalstate', 'off'],
        ]
        for argv in allowed:
            self.assertTrue(self.allows(EVERY_FIX, argv), argv)
        for argv in refused:
            self.assertFalse(self.allows(EVERY_FIX, argv), argv)

    def test_sudo_rs_skips_the_old_can_line(self):
        # Ubuntu 26.04's sudo-rs drops a line with a wildcard inside an
        # argument (the error goes to stderr) and lists the rest as sudo does
        listing = ('User lance may run the following commands on lance-vm:\n'
                   '    (ALL : ALL) ALL\n'
                   '    (root) NOPASSWD: /usr/bin/systemctl reboot\n')
        self.assertTrue(self.allows(listing, ['/usr/bin/systemctl', 'reboot']))
        self.assertFalse(self.allows(listing, ['/usr/bin/slcand']))

    def test_blanket_nopasswd_allows_everything(self):
        listing = ('User samri may run the following commands on m2:\n'
                   '    (ALL) ALL\n    (ALL) NOPASSWD: ALL\n')
        self.assertTrue(self.allows(listing, ['/sbin/shutdown', '-r', 'now']))

    def test_later_passwd_rule_takes_it_back(self):
        listing = ('User lance may run the following commands on m:\n'
                   '    (root) NOPASSWD: ALL\n'
                   '    (root) PASSWD: /sbin/shutdown\n')
        self.assertFalse(self.allows(listing, ['/sbin/shutdown', '-r', 'now']))
        self.assertTrue(self.allows(listing, ['/bin/kill']))

    def test_negated_command_and_other_runas_users(self):
        listing = ('User lance may run the following commands on m:\n'
                   '    (root) NOPASSWD: ALL, !/bin/su\n')
        self.assertFalse(self.allows(listing, ['/bin/su']))
        self.assertTrue(self.allows(listing, ['/bin/kill']))
        # As another user only: not as root
        listing = ('User lance may run the following commands on m:\n'
                   '    (ALL) ALL\n'
                   '    (postgres) NOPASSWD: /usr/bin/psql\n')
        self.assertFalse(self.allows(listing, ['/usr/bin/psql']))

    def test_no_listing_allows_nothing(self):
        self.assertFalse(self.allows('', ['/usr/bin/powermetrics']))


if __name__ == '__main__':
    unittest.main()
