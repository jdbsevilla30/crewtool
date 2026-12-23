"""Generate portable engineering standards without overwriting user documents."""
import hashlib
from pathlib import Path
import re

DOCUMENTS = {
    'README.md': '''# Project

Describe the project and its purpose here.

## Setup

Use the documented runtime version and install dependencies from the committed lockfile using the package manager's clean install command. Run the named tests in CONTRIBUTING.md before proposing changes.
''',
    'AGENTS.md': '''# Agent instructions

Read the requirements, acceptance criteria and decision log before changing code. Wait for prerequisite tickets and their merged revisions.

Use a separate worktree for each implementation in this project. For a Crewtool ticket, use the worktree assigned by the runner. For an approved fix from a report without a ticket, create a dedicated worktree before editing. Resume in the same worktree and preserve existing edits in the primary checkout and other worktrees.

Record the tested revision, named tests and actual outcomes. Review changes and run Gitleaks before delivery. Follow CONTRIBUTING.md for scoped commits, PRs and changelog decisions.
''',
    'CONTRIBUTING.md': '''# Contributing

Start from a clean setup using the committed lockfile and the package manager's clean install command. Document project-specific setup and named test commands here.

Check ticket dependencies and their merged revisions before starting. Use a dedicated worktree for each ticket and each approved fix from a report without a ticket. For ticketed work, use a scoped Conventional Commit with the ticket key, for example `feat(core): add feature (EX-1)`. The PR title must use the same scope and ticket key as the commits. Where available, use `workflow/conventions.py` to validate commit and PR conventions.

Run the named tests and Gitleaks; report the tested revision, commands and actual outcomes, including failures. Update CHANGELOG.md for user-facing changes or explain the rationale for skipping it. Record review and merge evidence in the PR.
''',
    'specs/product-requirements.md': '''# Product requirements

Describe the problem, users, goals and boundaries. Link each requirement to acceptance criteria and ticket dependencies.
''',
    'specs/acceptance-criteria.md': '''# Acceptance criteria

List observable criteria for each requirement and the named tests or other evidence used to verify them. Record actual outcomes and the tested revision.
''',
    'specs/decision-log.md': '''# Decision log

Record each decision, alternatives, rationale, date and relevant ticket or revision. Include subsequent revisions and merge evidence when decisions change.
''',
    '.github/pull_request_template.md': '''# Summary

Describe the change and link its ticket and dependencies. Use a scoped PR title with the same ticket key and scope as the commits.

## Verification

- Tested revision:
- Named tests and actual outcomes:
- Gitleaks result:
- Changelog update or rationale for skipping:
- Review and merge evidence:
''',
    'CHANGELOG.md': '''# Changelog

## Unreleased

Record user-facing changes here. Explain omissions in the PR.
''',
}
MARKER = re.compile(rb'<!-- standards-generator sha256:([0-9a-f]{64}) -->\n')


def digest(name, data):
    # A generated document copied to a different path belongs to the user there.
    return hashlib.sha256(name.encode('utf-8') + b'\0' + data).hexdigest().encode()


def render(name, body):
    data = body.encode('utf-8')
    return b'<!-- standards-generator sha256:' + digest(name, data) + b' -->\n' + data


def owned(name, data):
    marker = MARKER.match(data)
    return bool(marker and digest(name, data[marker.end():]) == marker.group(1))


def generate(root):
    """Write owned documents and return relative paths that collided."""
    root = Path(root)
    collisions = []
    for name, body in DOCUMENTS.items():
        path = root / name
        if path.is_symlink() or any(p.is_symlink() for p in path.parents if p != root.parent):
            collisions.append(name)
            continue
        if path.exists():
            if (not path.is_file() or path.stat().st_nlink != 1
                    or not owned(name, path.read_bytes())):
                collisions.append(name)
                continue
            path.write_bytes(render(name, body))
        else:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('xb') as stream:
                    stream.write(render(name, body))
            except (FileExistsError, NotADirectoryError):
                collisions.append(name)
    return collisions
