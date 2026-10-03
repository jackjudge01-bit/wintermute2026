# Workspace conventions

## Adding a project

1. Choose a descriptive lowercase name with hyphens and create `apps/<project-name>/`.
2. Add a README explaining the purpose, prerequisites, setup, run command, verification, and how to stop the project.
3. Keep dependencies and configuration local to the project. Include lockfiles when the ecosystem supports them.
4. Add the project to `docs/project-index.md`, including its command and port if applicable. Remove the empty-index notice when adding the first project.
5. Our own project code belongs to the local Wintermute repository on `workspace`. Keep third-party repositories and forks separate, register them in the repository inventory, and preserve their upstream history.

## Local history and public releases

The local master is `/home/jack/projects/wintermute2026`. Its GitHub `origin` remains `https://github.com/jackjudge01-bit/wintermute2026`. Local edits and commits do not publish anything. The `workspace` branch has no upstream; the default push mode is `simple`, so an ordinary push from that branch will refuse until an upstream is deliberately configured.

Do not configure `workspace` to track public `main`, and do not push the workspace branch as a release. Prepare selected finished code and documentation in a separate release staging checkout, excluding local configuration, credentials, datasets, generated output and private notes. Review its changes and commit history before an explicitly requested push.

The existing local `main` is preserved, including its 14 previously unpushed commits. It is not automatically approved for publication. `archive/central`, `archive/devicedb` and `archive/phone-node` preserve original project histories; those branches are local archival references, not release branches.

## Running projects

Look up the project in the index, read its README, install its documented dependencies as needed, and run its documented command from the project directory. Check for port conflicts before starting services. Record the URL and process/session details so the service can be stopped reliably.

## Shared resources

Keep project-specific documentation and plans with that project. Use `docs/` and `plans/` for work affecting multiple projects. Give reusable code in `shared/` a documented interface and explicit version or local package dependency; avoid hidden imports between projects.
