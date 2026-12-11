# Literate AI agent entry point

Read and follow `SKILL.md` before changing this framework or any project that uses its
canonical taxonomy. Treat that file as the provider-neutral onboarding authority.

Before picking new work, inspect the project task queue via `litai task queue`
and follow `skills/agent/manage-project-tasks/SKILL.md`: resume your own
in-progress task first, verify claim ownership via read-back before doing task
work, record durable checkpoints, and use explicit 72-hour reclaim recovery.

Before any worker-backed work, run `litai worker align --all` and follow
`skills/agent/align-workers/SKILL.md`; do not hand-repair workers. Use aligned
`workers.json` workers as pre-CI qualification agents for all changes before
going to hosted GitHub CI, which is slow: run on the host running the coding CLI
first, then aligned `workers.json` workers, and use hosted CI/CD only for
platform and action cells those cannot cover or when the project marks CI
mandatory.
