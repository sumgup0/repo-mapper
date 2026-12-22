# Security policy

repo-mapper reads repositories it must not trust: ones you cloned from somewhere
else, or that someone else controls. Its scripts are built so that such a
repository cannot:

- run code: nothing from the scanned repository is executed, installed or
  imported;
- stop a scan: malformed or hostile manifests and source files are refused with
  a warning, and the optional TypeScript and JavaScript parser runs in a separate process with
  memory and time limits;
- get a recognized secret into `repo-map.json`: known credential formats, and
  values under secret-looking keys in config files, are redacted;
- get a credential in a known format into `guide.html`: the renderer refuses the
  guide;
- run code in the browser that opens `guide.html`: text copied from the
  repository into the guide or its diagrams is escaped, and links other than
  web, mail and relative ones are not made clickable;
- get free text into the map unchecked: names and import strings from the
  repository are checked before they are written.

Two things are instructions to Claude, not checks made by a program: that it runs
nothing from the repository, and that it puts no other kind of secret in a guide.
The scripts cannot recognize every kind of secret; the
[honesty rules](core/reference/honesty-rules.md#secret-redaction-policy) say which
ones it misses. Read a guide before you share it. `repo-map.json` also holds the
full path of the scanned folder, which can include your user name.

A diagram copied from a repository can still make `guide.html` load an image from
another server, which tells that server that the guide was opened.

## Reporting a vulnerability

If you find a repository that breaks any of these, or that gets Claude to break
those instructions, please report it privately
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
