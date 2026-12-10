# Auto-update from GitHub `main`

The server pulls for itself: every few minutes `deploy/auto-update.sh` checks whether
`main` on GitHub has moved. If it has, it fast-forwards the checkout and runs
`docker compose up -d --build`. Nothing on the server needs to be reachable from the internet.

Uploaded maps and the database live in the `xyz-data` Docker volume and are not touched by updates.

## One-time setup on the server

Requirements: `git`, `docker compose`, `flock` (part of util-linux) and `cron`.

1. **Give the server read access to the private repo** with a deploy key:

   ```sh
   ssh-keygen -t ed25519 -f ~/.ssh/xyz-server-deploy -N ""
   cat ~/.ssh/xyz-server-deploy.pub
   ```

   Add the printed public key at
   GitHub → `m-eylon/xyz-server` → Settings → Deploy keys → *Add deploy key* (leave "Allow write access" off).

   Then tell SSH to use it for this repo, in `~/.ssh/config`:

   ```
   Host github-xyz-server
       HostName github.com
       User git
       IdentityFile ~/.ssh/xyz-server-deploy
       IdentitiesOnly yes
   ```

2. **Clone the repo** into a directory named `xyz-server`.
   Docker Compose prefixes the volume name with the directory name, so the name must match the
   Compose project the container already runs under (`xyz-server` → volume `xyz-server_xyz-data`).
   A different name would start the server with an empty data volume
   (the old data would still exist, under the old name).

   ```sh
   git clone git@github-xyz-server:m-eylon/xyz-server.git ~/xyz-server
   ```

3. **Run the first deploy by hand** and check the maps are still there:

   ```sh
   sh ~/xyz-server/deploy/auto-update.sh
   ```

4. **Schedule it** — `crontab -e`, as a user that may run `docker`:

   ```
   */5 * * * * sh $HOME/xyz-server/deploy/auto-update.sh >> $HOME/.local/state/xyz-server-deploy/deploy.log 2>&1
   ```

## Current installation

Installed on the office server (`office-server`, user `stastyle`) on 2026-11-19:
checkout in `~/xyz-server`, log in `~/.local/state/xyz-server-deploy/deploy.log`.
A copy of the database from before the projects migration is kept in the data volume
as `db.sqlite.bak-before-projects`.

## Day to day

- Push (or merge) to `main` → the server is running the new version within about 5 minutes.
- The log shows each update; a failed build is retried on the next run.
- If the script reports that it cannot fast-forward, someone edited files on the server:
  inspect with `git status`, then `git reset --hard origin/main` to discard those edits.

## Repository move

On 2026-12-10 the repo moved from `Stastyle/xyz-server` to `m-eylon/xyz-server`.
The server's deploy key was moved to the new repo and the checkout's `origin` was repointed:

```sh
git -C ~/xyz-server remote set-url origin git@github-xyz-server:m-eylon/xyz-server.git
```
