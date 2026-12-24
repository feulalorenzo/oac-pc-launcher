# Publishing a release

The players' installers are published as [GitHub releases](https://github.com/feulalorenzo/oac-pc-launcher/releases),
never inside the repository. Versions are `0.x.y`.

1. Write what is new in [CHANGELOG.md](../CHANGELOG.md) under `## 0.x.y`, with a part on what was and was not tried on
   real computers. It becomes the text of the release.
2. Commit and push, then build Windows and Linux from that commit. The installers hold the server's name, so whoever
   downloads them can read it.
   ```sh
   VER=0.x.y SERVER=<name of the server> ./package.sh
   ```
3. Mac: run the *Mac* workflow, download its artifact `OaC-mac` and add the server's name (see [HOSTING.md](HOSTING.md)),
   with `dist/OaC-Mac.zip` as the output. The version in the application is the one in `mac/bundle.sh`.
4. Check. This publishes nothing:
   ```sh
   ./release.sh 0.x.y
   ```
5. Publish:
   ```sh
   ./release.sh 0.x.y --publish
   ```

`release.sh` runs `tools/check_release.py` first and stops if an installer holds anything but the launcher: game files,
accounts, paths or names of the PC that built it. After publishing it downloads the files again and compares them.

A file that comes later, such as the Mac one, is added by the same command: files already published are left as they
are, and the notes are renewed. To change a published file, make a new version.

Options: `--repo OWNER/NAME` publishes in another repository, `--commit` names the commit the files were built from when
it is not the current one, `--stable` drops the "Pre-release" mark.
