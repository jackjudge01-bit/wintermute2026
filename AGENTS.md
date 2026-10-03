# Workspace instructions

- This is the local Wintermute master on branch `workspace`. Keep the existing GitHub `origin` connection. Do not publish workspace history or push changes unless the user explicitly requests publication.
- Public GitHub releases contain selected finished projects; prepare a curated release separately from the local workspace. Preserve `main` and `archive/*` histories during consolidation.
- ComfyUI, SillyTavern and ComfyUI-related project material are excluded from this consolidation.
- Preserve compatibility links and live installations. Third-party checkouts are registered through `../vendor/`; do not flatten their Git metadata or discard local changes.
- The user runs application tests. Do not run tests, inference, ingestion, benchmarks or deployments as part of workspace housekeeping.

- Keep each individual project in `apps/<project-name>/`.
- Read any project-specific instructions before working in that project.
- Update `docs/project-index.md` when creating a project or changing its run instructions.
- Keep each project's dependencies, configuration, README, and project-specific plans inside its directory.
- Put only intentionally reusable code in `shared/`; declare dependencies explicitly and verify affected projects when changing shared code.
- Record plans spanning projects in `plans/` and workspace documentation in `docs/`.
- Keep credentials out of source control. Document required environment variables in an example file containing no secrets.
- Before starting a service, check the project's documented command and port. Report its URL and how to stop it.
