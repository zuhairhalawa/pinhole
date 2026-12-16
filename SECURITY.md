# Security policy

## Reporting a vulnerability

Please report a suspected vulnerability **privately**, through GitHub:

1. Open <https://github.com/zuhairhalawa/pinhole/security/advisories/new> (the **Security** tab, then
   **Report a vulnerability**) and describe the problem.
2. If GitHub does not offer you that form, open an ordinary issue that says only "I would like to report a security
   problem privately", with no details. The maintainer will open a private advisory and invite you to it.

There is no email address for security reports. Do not put the details in a public issue, discussion or pull request.

A useful report has: what you found, the commit or version, the steps or the file that shows it, and what you think
an attacker gains.

Pinhole is kept by one person, on a best-effort basis. Reports are acknowledged when the maintainer can, with no
guaranteed response time and no bounty. Please allow time for a fix before you publish details.

## Supported versions

| Version | Supported |
|---|---|
| The latest release, and `main` | Yes |
| Anything older | No: update first |

## What counts

Pinhole reads files written by strangers, so these are in scope:

- A workflow or action file that makes either reader (`pinhole/parse.py`, `web/live/`) run code, crash, hang without
  being stopped, or read a file outside the folder it was given. The known cases and their tests are in the README
  section "Reading files written by strangers".
- A file or a repository, ref or path name that makes the command line or the page send a request to a host other
  than `api.github.com` and `raw.githubusercontent.com`, or changes the query that is sent.
- Text from a file that runs as script or markup in the browser page, or a way around the page's content security
  policy.
- The command line or the MCP server sending your `GITHUB_TOKEN` anywhere but GitHub, or printing it.
- A query through the MCP server or the page that changes the committed store, which is opened read-only.
- A problem in this repository's own workflows, including the publishing workflow.

## What does not count

- **A moving reference that Pinhole reports in someone else's repository.** That is a fact about their file. If you
  think it is a risk, tell that repository's maintainer.
- A wrong, missing or surprising result. That is a bug: open a normal issue with the repository, commit and command.
- GitHub's rate limits, or a file that is only slow to read and that the reader stops as designed.
- Vulnerabilities in the copied libraries under `web/vendor/` that are not reachable through this project. Report
  them to those projects.
- Anything that needs control of your own machine, browser or GitHub account first.
