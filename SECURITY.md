# Security policy

repo-mapper reads repositories it must not trust: ones you cloned from somewhere
else, or that someone else controls. It is built so that such a repository can
never:

- run code: nothing from the scanned repository is executed, installed or
  imported;
- stop a scan: malformed or hostile manifests and source files are refused with
  a warning, and the optional TypeScript parser runs in a separate process with
  memory and time limits;
- get secrets into the output: secret values are redacted from `repo-map.json`
  and never appear in a guide;
- get free text into the map unchecked: names and import strings from the
  repository are checked before they are written.

## Reporting a vulnerability

If you find a repository that breaks any of these, please report it privately
through GitHub: open the repository's **Security** tab and choose **Report a
vulnerability**. Do not open a public issue.

Include the smallest repository or file that shows the problem, the command you
ran, the Python version and operating system, and what happened.

You should get a reply within two weeks. Fixes are made on the latest version
only.

## Out of scope

- Anything that needs the attacker to change repo-mapper itself, your Python
  installation or your Claude Code settings.
- The guide's prose being wrong about a repository. Accuracy problems are bugs;
  please open a normal issue.
