# Deploying with auto-update from GitHub

`deploy/auto-update.sh` keeps a server in sync with the `main` branch: run it from cron every few
minutes and it checks whether `main` on GitHub has moved. If it has, it fast-forwards the checkout and
runs `docker compose up -d --build`. The server only pulls, so nothing on it has to be reachable from
the internet, and no CI service is needed.

Uploaded maps and the database live in the `xyz-data` Docker volume and are not touched by updates.

## How the script behaves

- **Does nothing unless `main` moved.** The last successfully deployed commit is kept in
  `.deployed-commit` (git-ignored).
- **Never overlaps.** A lock (`flock`) makes a run that starts while a long build is still going exit
  at once.
- **Retries failed deploys.** The marker is written only after the build and start succeed, so a
  failed build is tried again on the next run.
- **Fast-forward only.** If someone edited tracked files on the server, the merge fails loudly instead
  of discarding their edits.
- **Cleans up** dangling images after each successful deploy.
- `DEPLOY_BRANCH` overrides the branch (default `main`).

## One-time setup on the server

Requirements: `git`, Docker with the Compose plugin, `flock` (part of util-linux) and `cron`.

1. **Give the server read access to the repo.** For a public repo you can clone over HTTPS and skip
   this step. For a private one, use a read-only deploy key:

   ```sh
   ssh-keygen -t ed25519 -f ~/.ssh/xyz-server-deploy -N ""
   cat ~/.ssh/xyz-server-deploy.pub
   ```

   Add the printed public key on GitHub → your repo → Settings → Deploy keys → *Add deploy key*
   (leave "Allow write access" off). Then tell SSH to use it, in `~/.ssh/config`:

   ```
   Host github-xyz-server
       HostName github.com
       User git
       IdentityFile ~/.ssh/xyz-server-deploy
       IdentitiesOnly yes
   ```

2. **Clone the repo** into a directory named `xyz-server`:

   ```sh
   git clone git@github-xyz-server:<owner>/xyz-server.git ~/xyz-server
   ```

   Docker Compose prefixes the volume name with the directory name (`xyz-server` → volume
   `xyz-server_xyz-data`). Keep the directory name stable: cloning into a different name starts the
   server with an empty data volume (the old data still exists, under the old name).

3. **Optional: run behind a reverse proxy** instead of publishing port 8123 on the host. See
   [`docker-compose.proxy.example.yml`](docker-compose.proxy.example.yml).

4. **Run the first deploy by hand** and check that the app answers:

   ```sh
   sh ~/xyz-server/deploy/auto-update.sh
   ```

5. **Schedule it**: `crontab -e`, as a user that may run `docker`:

   ```
   */5 * * * * sh $HOME/xyz-server/deploy/auto-update.sh >> $HOME/.local/state/xyz-server-deploy/deploy.log 2>&1
   ```

   Create the log directory first: `mkdir -p ~/.local/state/xyz-server-deploy`.

## Day to day

- Push (or merge) to `main`: the server runs the new version within about 5 minutes.
- The log shows each update; a failed build is retried on the next run.
- If the script reports that it cannot fast-forward, someone edited files on the server:
  inspect with `git status`, then `git reset --hard origin/main` to discard those edits.
- Each deploy rebuilds the image and recreates the container, so expect a few seconds of downtime.
