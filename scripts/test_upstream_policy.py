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
        self.git('config', 'user.email', 'sync@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')
        self.write('app/service.ts', 'upstream service\n')
        self.write('app/removed/old.ts', 'old cloud service\n')
        self.write('app/unrelated.ts', 'original\n')
        self.write('package.json', json.dumps(
            {'name': 'mailspring', 'version': '1.0.0'}, indent=2) + '\n')
        self.write('app/desktop.in', 'Exec=<%= name %> %U\n')
        self.init_submodule()
        self.commit('upstream base')
        self.submodule_base = self.submodule_head()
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
                'manifests': [{'path': 'package.json', 'fields': {'name': 'bettermailspring-root'}}],
                'substitutions': [{
                    'path': 'app/desktop.in',
                    'replace': [
                        {'find': 'Exec=mailspring ', 'with': 'Exec=<%= name %> '},
                        {'find': 'mailspring://', 'with': '<%= name %>://'},
                    ],
                }],
            }],
        }
        self.write('scripts/upstream-policy.json', json.dumps(self.policy))
        self.write('app/service.ts', "export { Service } from './local-service';\n")
        self.write('app/local-service.ts', 'local implementation\n')
        self.write('app/spec/local-service-spec.ts', 'local behavior checks\n')
        self.write('package.json', json.dumps(
            {'name': 'bettermailspring-root', 'version': '1.0.0'}, indent=2) + '\n')
        self.git('rm', 'app/removed/old.ts')
        self.commit('local service')
        self.git('remote', 'add', 'upstream', '.')
        self.git('update-ref', 'refs/remotes/upstream/master', self.base)

    def git(self, *args, check=True):
        return subprocess.run(['git', *args], cwd=self.root, text=True, capture_output=True, check=check)

    def init_submodule(self):
        """An embedded repository: `git add .` records it as a gitlink at its HEAD."""
        (self.root / 'mailsync').mkdir()
        self.git('-C', 'mailsync', 'init', '-q', '-b', 'master')
        self.git('-C', 'mailsync', 'config', 'user.name', 'Sync Test')
        self.git('-C', 'mailsync', 'config', 'user.email', 'sync@example.invalid')
        (self.root / 'mailsync' / 'engine.c').write_text('sync v1\n')
        self.git('-C', 'mailsync', 'add', '.')
        self.git('-C', 'mailsync', 'commit', '-qm', 'mailsync v1')

    def submodule_head(self):
        return self.git('-C', 'mailsync', 'rev-parse', 'HEAD').stdout.strip()

    def advance_submodule(self, text):
        (self.root / 'mailsync' / 'engine.c').write_text(text)
        self.git('-C', 'mailsync', 'commit', '-aqm', 'mailsync change')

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
        self.write('package.json', json.dumps(
            {'name': 'mailspring', 'version': '2.0.0'}, indent=2) + '\n')
        self.write('app/desktop.in', 'Exec=mailspring mailto:\nExec=mailspring mailspring://open-calendar\n')
        self.advance_submodule('sync v2\n')
        self.commit('incoming changes')
        self.submodule_next = self.submodule_head()
        self.git('switch', 'master')
        self.write('app/unrelated.ts', 'local edit\n')
        # Stage only the edit: `git add .` would also record the submodule's
        # advanced HEAD, which belongs to the upstream branch's commit.
        self.git('add', 'app/unrelated.ts')
        self.git('commit', '-m', 'unrelated local edit')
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

    def test_resolve_keeps_fork_manifest_branding_with_upstream_version(self):
        self.incoming()
        output = self.policy_command('resolve')
        self.assertIn('Resolved fork branding in manifest: package.json', output)
        data = json.loads((self.root / 'package.json').read_text())
        self.assertEqual(data['name'], 'bettermailspring-root')
        self.assertEqual(data['version'], '2.0.0')

    def test_resolve_templates_hardcoded_desktop_entries(self):
        self.incoming()
        output = self.policy_command('resolve')
        self.assertIn('Applied fork substitutions: app/desktop.in', output)
        self.assertEqual(
            (self.root / 'app/desktop.in').read_text(),
            'Exec=<%= name %> mailto:\nExec=<%= name %> <%= name %>://open-calendar\n',
        )

    def test_verify_rejects_drifted_branding_and_untemplated_entries(self):
        self.write('package.json', json.dumps(
            {'name': 'mailspring', 'version': '1.0.0'}, indent=2) + '\n')
        self.git('add', 'package.json')
        output = self.policy_command('verify', expected=1)
        self.assertIn("package.json: expected name to stay 'bettermailspring-root'", output)

        self.write('package.json', json.dumps(
            {'name': 'bettermailspring-root', 'version': '1.0.0'}, indent=2) + '\n')
        self.git('add', 'package.json')
        self.write('app/desktop.in', 'Exec=mailspring mailto:\n')
        self.git('add', 'app/desktop.in')
        output = self.policy_command('verify', expected=1)
        self.assertIn('app/desktop.in: expected', output)
        self.assertIn('templated', output)

        self.write('app/desktop.in', 'Exec=<%= name %> %U\n')
        self.git('add', 'app/desktop.in')
        self.policy_command('verify')

    def test_verify_flags_a_lost_submodule_bump(self):
        self.incoming()
        self.policy_command('resolve')
        # The merge advanced the pointer; staging the stale checkout puts it back.
        self.git('update-index', '--cacheinfo', f'160000,{self.submodule_base},mailsync')
        output = self.policy_command('verify', expected=1)
        self.assertIn('mailsync: the merge advanced the submodule', output)
        self.git('update-index', '--cacheinfo', f'160000,{self.submodule_next},mailsync')
        self.write('app/unrelated.ts', 'resolved\n')
        self.git('add', 'app/unrelated.ts')
        self.policy_command('verify')


if __name__ == '__main__':
    unittest.main()
