# AI assistance
Codex drafted and implemented the application, policy, scenario generator, database scripts, interface, tests and documentation. Human team members should review, run and take responsibility for the parts they submit. This checkout contains no invented member credits.

Three observed issues during development:

1. The prototype plan originally required local Ollama inference and a separate model-hosting service. The project owner asked for NVIDIA-hosted inference. The implementation now uses the hosted NVIDIA chat endpoint and a server-side key.
2. An initial Windows PostgreSQL bootstrap used a relative password-file path. initdb reported a missing file. The private verification instance was initialised using an absolute native path.
3. The synthetic festival scenario used an age that puts delivery outside the festival period. Date arithmetic and the development evaluation exposed the disagreement. The frozen labels were retained, the issue documented and a distinct boundary test added.
