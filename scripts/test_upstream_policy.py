import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name('upstream_policy.py').resolve()


class UpstreamPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mailspring-sync-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git('init', '-b', 'master')
        self.git('config', 'user.name', 'Sync Test')
        self.git('config', 'user.email', 'sync@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')
        self.write('app/service.ts', 'upstream service\n')
        self.write('app/removed/old.ts', 'old cloud service\n')
        self.write('app/unrelated.ts', 'original\n')
        self.commit('upstream base')
        self.base = self.git('rev-parse', 'HEAD').stdout.strip()
        self.git('branch', 'upstream')
        self.policy = {
            'version': 1,
            'features': [{
                'id': 'local-service',
                'reason': 'Use a local service without cloud startup work.',
                'redirects': [{
                    'path': 'app/service.ts',
                    'exports': ["export { Service } from './local-service';"],
                }],
                'local': ['app/local-service.ts', 'app/spec/local-service-spec.ts'],
                'removed': ['app/removed/**'],
                'review': ['app/spec/*service*spec.ts'],
            }],
        }
        self.write('scripts/upstream-policy.json', json.dumps(self.policy))
        self.write('app/service.ts', "export { Service } from './local-service';\n")
        self.write('app/local-service.ts', 'local implementation\n')
        self.write('app/spec/local-service-spec.ts', 'local behavior checks\n')
        self.git('rm', 'app/removed/old.ts')
        self.commit('local service')
        self.git('remote', 'add', 'upstream', '.')
        self.git('update-ref', 'refs/remotes/upstream/master', self.base)

    def git(self, *args, check=True):
        return subprocess.run(['git', *args], cwd=self.root, text=True, capture_output=True, check=check)

    def write(self, path, text):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message):
        self.git('add', '.')
        self.git('commit', '-m', message)

    def policy_command(self, command, expected=0):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), command, '--base', self.base, '--upstream', 'upstream'],
            cwd=self.root, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result.stdout

    def incoming(self):
        self.git('switch', 'upstream')
        self.write('app/service.ts', 'changed upstream API\n')
        self.write('app/removed/old.ts', 'changed cloud service\n')
        self.write('app/removed/new.ts', 'new cloud service\n')
        self.write('app/spec/new-service-spec.ts', 'new upstream expectations\n')
        self.write('app/new.ts', "fetch('https://id.getmailspring.com/usage');\n")
        self.write('app/unrelated.ts', 'upstream edit\n')
        self.commit('incoming changes')
        self.git('switch', 'master')
        self.write('app/unrelated.ts', 'local edit\n')
        self.commit('unrelated local edit')
        result = self.git('merge', '--no-commit', '--no-ff', 'upstream', check=False)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_checks_a_valid_policy_from_worktree_and_index(self):
        self.policy_command('check')
        self.assertIn('staged merge checks passed', self.policy_command('verify'))

    def test_verify_reads_the_index_and_rejects_unstaged_changes(self):
        self.write('app/removed/reintroduced.ts', 'cloud code\n')
        self.git('add', '.')
        (self.root / 'app/removed/reintroduced.ts').unlink()
        output = self.policy_command('verify', expected=1)
        self.assertIn('reintroduced removed feature', output)
        self.assertIn('stage changes before verifying', output)

    def test_required_local_files_must_be_staged(self):
        self.policy['features'][0]['local'].append('app/new-local.ts')
        self.write('scripts/upstream-policy.json', json.dumps(self.policy))
        self.write('app/new-local.ts', 'not staged\n')
        self.git('add', 'scripts/upstream-policy.json')
        self.assertIn('missing local implementation', self.policy_command('verify', expected=1))

    def test_policy_checks_removed_binary_assets_without_decoding_them(self):
        path = self.root / 'app/removed/pixel.png'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'\x89PNG\r\n\x1a\n')
        self.git('add', '.')
        self.assertIn('reintroduced removed feature', self.policy_command('verify', expected=1))

    def test_resolves_declared_paths_and_preserves_unknown_conflicts(self):
        self.incoming()
        output = self.policy_command('resolve')
        self.assertIn('Kept local compatibility export', output)
        self.assertFalse((self.root / 'app/removed/new.ts').exists())
        self.assertFalse((self.root / 'app/removed/old.ts').exists())
        self.assertEqual(
            (self.root / 'app/service.ts').read_text(),
            "export { Service } from './local-service';\n",
        )
        self.assertEqual(self.git('diff', '--name-only', '--diff-filter=U').stdout.strip(), 'app/unrelated.ts')
        self.assertIn('unresolved merge conflict', self.policy_command('verify', expected=1))

    def test_final_review_reports_cleanly_merged_specs_and_cloud_code(self):
        self.incoming()
        self.policy_command('resolve')
        self.write('app/unrelated.ts', 'resolved\n')
        self.git('add', 'app/unrelated.ts')
        output = self.policy_command('verify')
        self.assertIn('upstream: app/spec/new-service-spec.ts', output)
        self.assertIn('upstream: app/service.ts', output)
        self.assertIn("app/new.ts: fetch('https://id.getmailspring.com/usage')", output)

    def test_resolver_refuses_to_overwrite_unregistered_local_exports(self):
        self.write('app/service.ts', 'a different local integration\n')
        self.commit('changed local integration without updating policy')
        self.incoming()
        output = self.policy_command('resolve', expected=1)
        self.assertIn('Refusing to replace an undeclared local edit', output)


if __name__ == '__main__':
    unittest.main()
