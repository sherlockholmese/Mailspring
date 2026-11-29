#!/usr/bin/env python3
"""Review and verify the fork's deliberate departures from upstream."""

import argparse
import fnmatch
import json
import re
import subprocess
from pathlib import Path


MANIFEST = "scripts/upstream-policy.json"
CLOUD_PATTERN = re.compile(
    r"getmailspring\.com|IdentityStore|FeatureUsageStore|Sentry|@sentry/|"
    r"mailspring-api-request|https?://(?:id|api)\.getmailspring\.com",
    re.IGNORECASE,
)


def git(*args, check=True):
    result = subprocess.run(["git", *args], capture_output=True, check=check)
    return result.stdout.decode("utf-8", errors="replace")


def matches(path, patterns):
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


def paths(*args):
    return set(filter(None, git(*args, "-z").split("\0")))


def read_file(path, staged=False):
    if staged:
        result = subprocess.run(["git", "show", f":{path}"], capture_output=True)
        return result.stdout.decode() if result.returncode == 0 else None
    file = Path(path)
    return file.read_text() if file.is_file() else None


def redirect_text(redirect):
    return "".join(line + "\n" for line in redirect["exports"])


def declared_paths(feature):
    declared = feature.get("removed", []) + feature.get("review", [])
    declared += feature.get("local", [])
    declared += [r["path"] for r in feature.get("redirects", [])]
    declared += [m["path"] for m in feature.get("manifests", [])]
    declared += [s["path"] for s in feature.get("substitutions", [])]
    return declared


def load_policy(staged=False):
    content = read_file(MANIFEST, staged)
    if content is None:
        raise ValueError(f"Missing {'staged ' if staged else ''}{MANIFEST}")
    policy = json.loads(content)
    if policy["version"] != 1:
        raise ValueError("Unsupported upstream policy version")
    for feature in policy["features"]:
        for path in declared_paths(feature):
            if Path(path).is_absolute() or ".." in Path(path).parts:
                raise ValueError(f"Policy paths must stay within the repository: {path}")
        for substitution in feature.get("substitutions", []):
            for rule in substitution["replace"]:
                if not rule["find"]:
                    raise ValueError(f"Empty substitution pattern in {substitution['path']}")
    return policy


def check_branding(policy, staged=False):
    errors = []
    for feature in policy["features"]:
        for manifest in feature.get("manifests", []):
            content = read_file(manifest["path"], staged)
            if content is None:
                errors.append(f"{manifest['path']}: missing package manifest")
                continue
            try:
                data = json.loads(content)
            except json.JSONDecodeError:
                errors.append(f"{manifest['path']}: not valid JSON")
                continue
            for key, expected in manifest["fields"].items():
                if data.get(key) != expected:
                    errors.append(
                        f"{manifest['path']}: expected {key} to stay {expected!r}"
                    )
        for substitution in feature.get("substitutions", []):
            content = read_file(substitution["path"], staged)
            if content is None:
                errors.append(f"{substitution['path']}: missing templated file")
                continue
            for rule in substitution["replace"]:
                if rule["find"] in content:
                    errors.append(
                        f"{substitution['path']}: expected {rule['find']!r} templated"
                        f" to {rule['with']!r}"
                    )
    return errors


def check_submodule_pointer():
    """Upstream bumps the mailsync submodule on most releases. A merge stages the
    new pointer, but staging the submodule's stale working-tree checkout puts the
    old commit back, silently dropping the bump."""
    merging = git("rev-parse", "--verify", "MERGE_HEAD", check=False).strip()
    if not merging:
        return []

    def pointer(ref):
        return git("ls-tree", ref, "mailsync").split()[2].strip()

    staged = git("ls-files", "-s", "mailsync").split()[1]
    ours, theirs = pointer("HEAD"), pointer(merging)
    merge_base = git("merge-base", "HEAD", merging).strip()
    if ours == pointer(merge_base) and theirs != pointer(merge_base) and staged != theirs:
        return [
            f"mailsync: the merge advanced the submodule to {theirs}, "
            f"but the index holds {staged}. Run "
            f"`git -C mailsync checkout {theirs} && git add mailsync`."
        ]
    return []


def check_policy(policy, staged=False):
    errors = []
    candidates = paths("ls-files")
    for feature in policy["features"]:
        for redirect in feature.get("redirects", []):
            if read_file(redirect["path"], staged) != redirect_text(redirect):
                errors.append(f"{redirect['path']}: expected the declared local exports")
        for path in feature.get("local", []):
            if read_file(path, staged) is None:
                errors.append(f"{path}: missing local implementation or regression spec")
        removed = feature.get("removed", [])
        present = {p for p in candidates if matches(p, removed) and (staged or Path(p).is_file())}
        if not staged:
            for pattern in removed:
                present.update(str(p) for p in Path('.').glob(pattern) if p.is_file())
        errors.extend(f"{p}: reintroduced removed feature ({feature['id']})" for p in sorted(present))
    return errors


def review(policy, base, upstream):
    changed = paths("diff", "--name-only", base, upstream)
    staged = paths("diff", "--cached", "--name-only", "HEAD")
    print(f"Reviewing upstream {base}..{upstream} and staged changes:")
    for feature in policy["features"]:
        patterns = feature.get("review", []) + feature.get("removed", [])
        patterns += [r["path"] for r in feature.get("redirects", [])]
        relevant = sorted(p for p in changed | staged if matches(p, patterns))
        if relevant:
            print(f"\n{feature['id']}: {feature['reason']}")
            for path in relevant:
                origin = "upstream" if path in changed else "staged"
                print(f"  {origin}: {path}")
            for path in feature.get("local", []):
                print(f"  local: {path}")

    # Scan after staging as well as before resolution: Git omits unresolved hunks
    # from a normal cached patch, and incoming cloud code may merge without a conflict.
    patch = git("diff", "--cached", "--no-color", "--unified=0", "HEAD", "--", "app")
    current = ""
    hits = []
    for line in patch.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
        elif line.startswith("+") and not line.startswith("+++") and CLOUD_PATTERN.search(line):
            hits.append(f"  {current}: {line[1:][:180]}")
    if hits:
        print("\nReview added cloud-related code (mentions may be compatibility code):")
        print("\n".join(hits))


def resolve_manifests(policy):
    for feature in policy["features"]:
        for manifest in feature.get("manifests", []):
            path = manifest["path"]
            if path not in paths("diff", "--name-only", "--diff-filter=U"):
                continue
            theirs = subprocess.run(
                ["git", "show", f":3:{path}"], capture_output=True
            )
            if theirs.returncode:
                raise ValueError(f"Refusing to resolve {path} without an incoming version")
            data = json.loads(theirs.stdout.decode())
            for key, value in manifest["fields"].items():
                data[key] = value
            Path(path).write_text(json.dumps(data, indent=2) + "\n")
            git("add", "--", path)
            print(f"Resolved fork branding in manifest: {path}")


def resolve_substitutions(policy):
    unresolved = paths("diff", "--name-only", "--diff-filter=U")
    for feature in policy["features"]:
        for substitution in feature.get("substitutions", []):
            path = substitution["path"]
            content = read_file(path)
            if path in unresolved:
                theirs = subprocess.run(
                    ["git", "show", f":3:{path}"], capture_output=True
                )
                if theirs.returncode:
                    continue
                content = theirs.stdout.decode()
            elif content is None:
                continue
            resolved = content
            for rule in substitution["replace"]:
                resolved = resolved.replace(rule["find"], rule["with"])
            if resolved != content or path in unresolved:
                Path(path).write_text(resolved)
                git("add", "--", path)
                print(f"Applied fork substitutions: {path}")


def resolve(policy):
    git("rev-parse", "--verify", "MERGE_HEAD")
    candidates = paths("ls-files")
    for feature in policy["features"]:
        for redirect in feature.get("redirects", []):
            path = redirect["path"]
            expected = redirect_text(redirect)
            if git("show", f"HEAD:{path}") != expected:
                raise ValueError(f"Refusing to replace an undeclared local edit in {path}")
            if read_file(path) != expected or path in paths("diff", "--name-only", "--diff-filter=U"):
                Path(path).write_text(expected)
                git("add", "--", path)
                print(f"Kept local compatibility export: {path}")
        for path in sorted(p for p in candidates if matches(p, feature.get("removed", []))):
            git("rm", "-f", "--", path)
            print(f"Kept removed ({feature['id']}): {path}")
    resolve_manifests(policy)
    resolve_substitutions(policy)


def review_refs(base=None, upstream=None):
    merging = git("rev-parse", "--verify", "MERGE_HEAD", check=False).strip()
    upstream = upstream or merging or "upstream/master"
    return base or git("merge-base", "HEAD", upstream).strip(), upstream


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "review", "resolve", "verify"])
    parser.add_argument("--base", help="previous upstream merge base, for an explicit review")
    parser.add_argument("--upstream", help="incoming upstream ref (defaults to MERGE_HEAD or upstream/master)")
    args = parser.parse_args()
    root = git("rev-parse", "--show-toplevel").strip()
    # Resolve paths consistently even when called from a repository subdirectory.
    import os
    os.chdir(root)
    staged = args.command == "verify"
    policy = load_policy(staged)
    if args.command == "resolve":
        resolve(policy)
    if args.command in ("review", "verify", "resolve"):
        review(policy, *review_refs(args.base, args.upstream))
    errors = check_policy(policy, staged)
    errors += check_branding(policy, staged)
    if args.command == "verify":
        errors += check_submodule_pointer()
    if args.command == "verify":
        errors.extend(f"{p}: unresolved merge conflict" for p in sorted(paths("diff", "--name-only", "--diff-filter=U")))
        errors.extend(f"{p}: stage changes before verifying" for p in sorted(paths("diff", "--name-only")))
        whitespace = subprocess.run(
            ["git", "diff", "--cached", "--check"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if whitespace.returncode:
            errors.append("Staged patch failed whitespace checks:\n" + whitespace.stdout + whitespace.stderr)
    for error in errors:
        print(f"ERROR: {error}")
    if errors:
        return 1
    print(f"\nFork policy {'and staged merge ' if staged else ''}checks passed.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, subprocess.CalledProcessError) as error:
        print(f"ERROR: {error}")
        raise SystemExit(1)
