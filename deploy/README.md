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
   GitHub → `Stastyle/xyz-server` → Settings → Deploy keys → *Add deploy key* (leave "Allow write access" off).

   Then tell SSH to use it for this repo, in `~/.ssh/config`:

   ```
   Host github-xyz-server
       HostName github.com
       User git
       IdentityFile ~/.ssh/xyz-server-deploy
       IdentitiesOnly yes
   ```

2. **Replace the existing copy of the code with a clone.**
   Clone into a directory with the *same name* as the one the server runs from today.
   Docker Compose prefixes the volume name with the directory name, so a different name
   would start the server with an empty data volume (the old data would still exist, under the old name).

   ```sh
   cd /path/to/parent
   docker compose -f xyz-server/docker-compose.yml down    # volumes are kept
   mv xyz-server xyz-server.old
   git clone git@github-xyz-server:Stastyle/xyz-server.git xyz-server
   ```

3. **Run the first deploy by hand** and check the maps are still there:

   ```sh
   sh xyz-server/deploy/auto-update.sh
   ```

4. **Schedule it** — `crontab -e`, as a user that may run `docker`:

   ```
   */5 * * * * sh /path/to/parent/xyz-server/deploy/auto-update.sh >> /var/log/xyz-server-update.log 2>&1
   ```

## Day to day

- Push (or merge) to `main` → the server is running the new version within about 5 minutes.
- The log shows each update; a failed build is retried on the next run.
- If the script reports that it cannot fast-forward, someone edited files on the server:
  inspect with `git status`, then `git reset --hard origin/main` to discard those edits.
