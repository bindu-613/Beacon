# Deploy Beacon on AWS (one EC2 instance)

A beginner-friendly walkthrough for putting Beacon on a single `t3.micro`
instance with Docker Compose, CloudWatch Logs and a daily database backup.

Nothing here uses a managed database, a load balancer or a container service —
deliberately. This is a portfolio demo: one small box, one compose file, logs
you can read from the console.

- **Stack:** one EC2 instance → Docker → three containers (`web`, `api`, `db`)
- **Database:** PostgreSQL 16 in a container, data on a named Docker volume
- **AI:** the offline mock provider only. No LLM key exists on the server
- **Logs:** the API and web containers ship to CloudWatch Logs, 7-day retention
- **Public entry point:** the web container on port 80 (nginx), optionally 443
  via Caddy
- **Time:** about 40–60 minutes the first time, most of it waiting for the
  frontend build on a micro instance

> Cost: roughly **$4–12/month** outside the free tier. See
> [Monthly cost](#monthly-cost) for the breakdown.

---

## Before you start

Do these three things once, in the AWS console. They are what keeps a demo
cheap and a leaked key harmless.

### 0.1 Choose a region

Pick the region closest to you and **use it for everything** (instance,
CloudWatch log groups, Elastic IP, console links). This guide uses
`us-east-1`; substitute yours. Its code is `USE1` in some console URLs.

### 0.2 Billing budget alert

1. Console → search **Billing** → **Budgets** → **Create budget**.
2. **Budget setup:** *Use a template* → **Monthly cost budget**.
3. Budget name `beacon-demo`, amount **5** USD, email address yours.
4. Create. You get an email at 85% of the budget; that is your early warning
   that something was left running.

### 0.3 A non-root IAM user for yourself (with MFA)

The root account can do anything and has no spending limits. Use it once to
create a normal user, then sign in as that user.

1. Console → **IAM** → **Users** → **Create user**, name `bindu-admin`.
2. Tick **Provide user access to the AWS Management Console**.
3. **Attach policies directly** → `AdministratorAccess` (fine for a personal
   demo account; scope it down for anything real).
4. Create the user, open it → **Security credentials** → **Assign MFA device**
   → authenticator app.
5. Sign out, sign back in as `bindu-admin`.

### 0.4 Two facts you will need

- **Account ID**: top-right menu → *Account* → *Account ID* (12 digits).
- **Your public IP**: <https://checkip.amazonaws.com> — the security group
  will allow SSH only from it.

---

## Step 1 — Create the CloudWatch log groups (7-day retention)

The log driver can create groups itself, but a group created by the driver has
**no retention** (logs are kept forever and billed). Create them first, so the
retention is right from the first byte.

Console → **CloudWatch** → **Logs** → **Log groups** → **Create log group**:

| Log group name | Retention |
|---|---|
| `/beacon/api` | 7 days |
| `/beacon/web` | 7 days |

For each: create it, then **Actions → Edit retention setting → 7 days**.

> If you skip this step the stack still works: `awslogs-create-group: "true"` in
> `docker-compose.prod.yml` creates the group, and you set retention afterwards.

---

## Step 2 — IAM role for the instance (CloudWatch Logs only)

The containers need permission to write logs and nothing else. No S3, no EC2
read, no `logs:*`.

1. Open `deploy/cloudwatch-logs-policy.json` in this repository and replace
   `REGION` and `ACCOUNT_ID` with your two values, e.g.
   `arn:aws:logs:us-east-1:123456789012:log-group:/beacon/api:*`.
2. Console → **IAM** → **Roles** → **Create role**.
3. Trusted entity: **AWS service** → **EC2** → Next.
4. Skip the managed policies → Next → Role name `beacon-ec2-logs` → Create.
5. Open the role → **Add permissions** → **Create inline policy** → **JSON**
   tab → paste the edited file → Next → policy name `beacon-cloudwatch-logs`
   → Create policy.

What the four actions are for, if an interviewer asks:

| Action | Why |
|---|---|
| `logs:CreateLogGroup` | only because `awslogs-create-group` is on; the groups normally already exist |
| `logs:DescribeLogStreams` | the driver looks a stream up before writing |
| `logs:CreateLogStream` | one stream per container (`api`, `web`) |
| `logs:PutLogEvents` | the actual writes |

Both log-group ARNs end in `:*`, which covers the streams inside them. No other
resource in the account is reachable with this policy.

---

## Step 3 — Launch the instance

Console → **EC2** → **Instances** → **Launch instances**.

1. **Name:** `beacon-demo`.
2. **AMI:** *Amazon Linux 2023* (x86_64, free-tier eligible).
3. **Instance type:** `t3.micro` (free-tier eligible in most regions; `t2.micro`
   works identically — the compose file is the same).
4. **Key pair:** *Create new key pair* → name `beacon-key`, type RSA, format
   `.pem` → download it. You cannot download it again.
5. **Network settings → Edit:**
   - VPC: default is fine.
   - **Auto-assign public IP:** enabled.
   - **Security group** → *Create security group*, name `beacon-sg`, then add:

     | Type | Port | Source | Why |
     |---|---|---|---|
     | SSH | 22 | **My IP** | admin access, nobody else |
     | HTTP | 80 | Anywhere (0.0.0.0/0) | the demo |
     | HTTPS | 443 | Anywhere (0.0.0.0/0) | only if you add Caddy |

     Do **not** open 5432 (Postgres) or 8000 (API): they are container-internal
     and are not published by `docker-compose.prod.yml`.
6. **Advanced details → IAM instance profile:** `beacon-ec2-logs` (the role from
   step 2). Attaching it here avoids a stop/start later.
7. Launch and wait for **2/2 checks passed**.

---

## Step 4 — Connect over SSH

On your own machine, in the folder where the `.pem` file downloaded:

```bash
chmod 400 beacon-key.pem
ssh -i beacon-key.pem ec2-user@<public-ip>
```

`Permission denied (publickey)` almost always means the key file is readable by
other users (`chmod 400`) or you connected as `ubuntu` instead of `ec2-user`.

Keep this shell: every command below runs on the instance.

---

## Step 5 — Docker, compose plugin and swap

```bash
sudo dnf update -y
sudo dnf install -y docker git

# Docker daemon on boot, and `docker` without sudo for ec2-user.
sudo systemctl enable --now docker
sudo usermod -aG docker ec2-user
newgrp docker          # or log out and back in

# The compose plugin is a single binary; AL2023 has no package for it.
sudo mkdir -p /usr/local/lib/docker/cli-plugins
sudo curl -SL https://github.com/docker/compose/releases/download/v2.39.1/docker-compose-linux-x86_64 \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-compose

docker version && docker compose version
```

**Add 2 GB of swap.** A `t3.micro` has 1 GB of RAM; the frontend build (Vite +
TypeScript) is the memory peak, and without swap the kernel kills it and you see
an unexplained `exit code 137`.

```bash
sudo dd if=/dev/zero of=/swapfile bs=1M count=2048
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

---

## Step 6 — Clone the repo and create the production env file

```bash
git clone https://github.com/bindu-613/Beacon.git
cd Beacon

cp .env.prod.example .env
# A strong password the development default cannot be mistaken for.
openssl rand -hex 24
```

> These deployment files must be on `main` before this step: commit and push
> them from your laptop first, or the clone will have no
> `docker-compose.prod.yml`.

Edit `.env` (`nano .env`) and set:

- `POSTGRES_PASSWORD=` the value you just generated
- `CORS_ORIGINS=["http://<public-ip>"]` — the address the browser will use,
  exactly, and nothing else. With Caddy later: `https://your-domain`.
- `AWS_REGION=` the region from step 0.1

Then lock the file down:

```bash
chmod 600 .env
```

`.env` is in `.gitignore`, so it never reaches GitHub. Nothing else on the
server holds a secret — there is no LLM key to leak.

---

## Step 7 — Start the stack

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

The first build takes 5–15 minutes on a micro instance. Watch it come up:

```bash
docker compose -f docker-compose.prod.yml ps           # api and web: (healthy)
docker compose -f docker-compose.prod.yml logs -f api  # JSON request logs
```

The API container runs `alembic upgrade head` before uvicorn, so a fresh volume
gets the schema automatically.

**Load the demo data once** (51 incidents, notes and a few insights):

```bash
docker compose -f docker-compose.prod.yml exec api python -m app.seed --reset
```

> If the API container is restarting instead of healthy, read
> `docker compose -f docker-compose.prod.yml logs api`. The most common cause is
> a `.env` that still has `POSTGRES_PASSWORD=incident`: the API refuses to start
> in production with the development password and says so in one line.

---

## Step 8 — Elastic IP (so the address never changes)

Without this, stopping the instance changes the public IP and every link and
CORS origin you configured breaks.

Console → **EC2** → **Elastic IPs** → **Allocate Elastic IP address** →
Allocate. Then **Actions → Associate Elastic IP address** → instance
`beacon-demo` → Associate.

Re-check `.env`: if the address differs from what you used in step 6, update
`CORS_ORIGINS` and restart:

```bash
docker compose -f docker-compose.prod.yml up -d
```

---

## Step 9 — HTTPS (optional)

Plain HTTP works, but browsers mark the site "Not secure" and the browser
console shows a mixed-content/unencrypted warning; that is the only limitation
for this demo (no cookies, no auth, nothing secret is typed in). If you have a
domain, Caddy gets a free Let's Encrypt certificate automatically.

1. At your DNS provider, point `beacon.example.com` **A** → your Elastic IP.
2. On the instance, create `Caddyfile` next to the compose file:

   ```caddyfile
   beacon.example.com {
       reverse_proxy web:8080
   }
   ```

3. Set `TRUSTED_PROXY_HOPS=1` in the production `.env`. Caddy is now a
   second proxy in front of nginx, so the browser's address is one entry
   further left in `X-Forwarded-For`; with the default `0` every visitor
   would share Caddy's address and one rate-limit budget.

4. Add a `caddy` service to `docker-compose.prod.yml` (do not commit your
   domain if you would rather not; keep it local to the server):

   ```yaml
     caddy:
       image: caddy:2.8-alpine
       restart: unless-stopped
       ports:
         - "80:80"
         - "443:443"
       volumes:
         - ./Caddyfile:/etc/caddy/Caddyfile:ro
         - caddy-data:/data
         - caddy-config:/config
       depends_on:
         - web
   ```

   and add `caddy-data:` / `caddy-config:` under `volumes:`, and change the
   `web` service's `ports:` to `expose: ["8080"]` so nginx is no longer public.

5. `docker compose -f docker-compose.prod.yml up -d`, set
   `CORS_ORIGINS=["https://beacon.example.com"]` in `.env`, and restart.
6. Check `https://beacon.example.com/health`.

Caddy needs ports 80 and 443 reachable from the internet for the certificate
challenge, and its logs stay on the instance (add the same `logging:` block as
`web` if you want them in CloudWatch).

---

## Step 10 — Smoke test

Run these in order. Each one is a click you would also do in an interview.

| # | Check | Expected |
|---|---|---|
| 1 | `curl -s http://<ip>/health` | `{"status":"ok","database":"ok","environment":"production","version":"0.1.0","ai_mode":"demo","llm_provider":"mock"}` |
| 2 | Open `http://<ip>/` | Incident list loads, "Demo mode" badge visible, stats cards filled |
| 3 | Type `memory` in search | List narrows; clearing it restores the full list |
| 4 | Open any incident | Timeline notes and both insight panels render |
| 5 | Press **Regenerate** on the summary | Text appears with `sample output · mock-local` in the footer |
| 6 | Add a note | Note appears in the timeline immediately |
| 7 | Browser devtools → Network → the note request → response headers | `x-request-id: <uuid>` |
| 8 | CloudWatch → Logs Insights → `/beacon/api` (see below) | the matching JSON line for that request ID |
| 9 | `docker compose -f docker-compose.prod.yml ps` | `db`, `api`, `web` all `(healthy)` |

### CloudWatch Logs Insights queries

Console → **CloudWatch** → **Logs** → **Logs Insights** → select `/beacon/api`.

**Find ERROR lines** (the API logs JSON, so filter on the level field):

```
fields @timestamp, level, message, request_id, path, status_code
| filter level = "ERROR" or level = "CRITICAL"
| sort @timestamp desc
| limit 50
```

**Requests grouped by status code** (last 60 minutes by default):

```
fields @timestamp, status_code, path, latency_ms
| filter ispresent(status_code)
| stats count() as requests, avg(latency_ms) as avg_ms, max(latency_ms) as max_ms by status_code
| sort requests desc
```

**Follow one request end to end** — paste the ID from the browser:

```
fields @timestamp, level, message, request_id, method, path, status_code, latency_ms
| filter request_id = "PASTE-THE-UUID"
| sort @timestamp asc
```

**Rate-limit hits** (proves the middleware is live on the deployed box):

```
fields @timestamp, bucket, client_ip, retry_after_seconds
| filter event = "rate_limited"
| stats count() by bucket
```

### Optional: 5xx metric filter and alarm

1. `/beacon/api` → **Actions → Create metric filter**.
2. Filter pattern:

   ```
   { $.status_code >= 500 }
   ```

3. Metric namespace `Beacon`, metric name `Api5xx`, value `1`, default value
   `0` → Create.
4. **Alarms → Create alarm** → `Beacon Api5xx` → statistic **Sum**, period
   **5 minutes**, threshold **Greater than 1**, treat missing data as
   *not breaching*.
5. Notification: create an SNS topic with your email and subscribe to it (AWS
   sends a confirmation email — click it, or the alarm is silent).

Free tier includes 10 alarms and 10 metric filters.

---

## Step 11 — Backups

`scripts/backup-db.sh` runs `pg_dump` inside the `db` container and writes
`~/beacon-backups/beacon-<UTC timestamp>.sql.gz`, deleting dumps older than 14
days.

```bash
cd ~/Beacon
chmod +x scripts/backup-db.sh
./scripts/backup-db.sh
ls -lh ~/beacon-backups
```

Daily at 03:00 UTC:

```bash
( crontab -l 2>/dev/null; echo '0 3 * * * cd /home/ec2-user/Beacon && ./scripts/backup-db.sh >> /home/ec2-user/beacon-backup.log 2>&1' ) | crontab -
crontab -l
```

**Copy dumps off the instance.** A backup on the same disk as the database
survives a bad migration, not a lost instance. From your own machine:

```bash
scp -i beacon-key.pem 'ec2-user@<ip>:~/beacon-backups/*.sql.gz' ./
```

(That is the free, boring option. An S3 bucket with lifecycle rules is the
obvious next step; it needs a broader IAM policy than the logging-only role.)

### Restore

Stop the API first so nothing writes during the restore, then replay the dump
(`--clean --if-exists` means the dump drops and recreates its tables):

```bash
cd ~/Beacon
docker compose -f docker-compose.prod.yml stop api

gunzip -c ~/beacon-backups/beacon-20260101T030000Z.sql.gz \
  | docker compose -f docker-compose.prod.yml exec -T db \
    psql --username incident --dbname incident_tracker

docker compose -f docker-compose.prod.yml start api
```

Verify with `/health` and the incident list. If you restored into a brand-new
volume, the API's `alembic upgrade head` on start reconciles the schema
afterwards.

---

## Troubleshooting

### A container is unhealthy or restarting

```bash
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs --tail 100 api
```

- **`api` restarting, log says the database password is the development
  default** → fix `POSTGRES_PASSWORD` in `.env`. The check exists so a public
  demo is never served on a guessable password.
- **`api` cannot connect to the database** → `docker compose ... logs db`. If
  you *changed* `POSTGRES_PASSWORD` after the first start, Postgres kept the old
  one: the variable only applies when the volume is initialised. Either set the
  old value back, or
  `docker compose -f docker-compose.prod.yml exec db psql -U incident -d incident_tracker -c "ALTER USER incident WITH PASSWORD 'new';"`
  and update `.env`.
- **`web` healthy but the page is blank** → `docker compose ... logs web`; the
  template step needs `BACKEND_URL`, which the compose file sets.

### Nothing answers on port 80

1. `curl -I http://127.0.0.1` **on the instance** — if that works, the problem is
   the network, not Docker.
2. EC2 → the instance → **Security** → security group → confirm HTTP/80 from
   `0.0.0.0/0`.
3. Confirm you are using the **Elastic IP**, not an old public IP.

### CloudWatch shows nothing

```bash
docker inspect --format '{{.HostConfig.LogConfig.Type}} {{json .HostConfig.LogConfig.Config}}' beacon-api-1
```

- `Type: json-file` → the container was started with the dev compose file. Use
  `-f docker-compose.prod.yml`.
- `CannotPutLogEvents` / `AccessDenied` in `docker compose logs` → the instance
  role is missing or the policy ARNs have the wrong region/account ID. Check with
  `curl -s http://169.254.169.254/latest/meta-data/iam/security-credentials/`
  (should print `beacon-ec2-logs`).
- Wrong region in `.env` → the driver writes to a group in another region.

### Out of memory (build fails with exit 137, or the site 502s under load)

```bash
free -h
docker stats --no-stream
sudo dmesg | grep -i -E 'oom|killed process'
```

Add or enlarge swap (step 5). Keep `LOG_LEVEL=INFO`, and do not add uvicorn
workers: the rate limiter is per process, so extra workers also multiply the
effective budget.

### Disk full

```bash
df -h /
docker system df
docker image prune -f          # old build layers
```

The 8 GiB default volume is enough for this demo once old images are pruned;
CloudWatch, not the disk, holds the logs.

---

## Monthly cost

`us-east-1` on-demand prices, December 2026. Check the
[AWS pricing calculator](https://calculator.aws) for your region.

| Item | Price | Free tier |
|---|---|---|
| `t3.micro` running 24/7 | ~$7.60 | 750 h/month for 12 months |
| 8 GiB gp3 EBS volume | ~$0.64 | 30 GiB for 12 months |
| Public IPv4 (Elastic IP while attached) | ~$3.65 | not included since Feb 2024 |
| CloudWatch Logs ingest | 5 GB/month free, then $0.50/GB | demo logs are a few MB/month |
| CloudWatch Logs storage (7-day retention) | ~$0.03/GB-month | — |
| CloudWatch metric filter + alarm | $0.10–0.30 | 10 alarms, 10 filters free |
| Data transfer out | $0.09/GB after 100 GB | 100 GB/month |

**Realistic total:** about **$4/month** inside the 12-month free tier (the IPv4
address is charged either way), about **$12/month** after it. Stop the instance
when you are not interviewing and it drops to storage + IP.

---

## Teardown — everything to delete so billing stops

Do these in order in the console. Anything left behind keeps charging.

1. **Instance:** EC2 → Instances → select `beacon-demo` → *Instance state* →
   **Terminate**. Its EBS volume goes with it if *Delete on termination* is
   enabled (the default for the root volume — check the **Storage** tab).
2. **Elastic IP:** EC2 → Elastic IPs → select → **Actions → Release Elastic IP
   address**. An *unassociated* EIP is billed, so this matters even after the
   instance is gone.
3. **Leftover volumes:** EC2 → Volumes → delete any `available` volume tagged
   for this instance.
4. **Snapshots:** EC2 → Snapshots → delete any you created.
5. **CloudWatch log groups:** CloudWatch → Logs → Log groups → select
   `/beacon/api` and `/beacon/web` → **Actions → Delete**.
6. **Alarm and metric filter:** CloudWatch → Alarms → delete `Beacon Api5xx`;
   `/beacon/api` → Metric filters → delete it. Delete the SNS topic and
   subscription too.
7. **Security group:** EC2 → Security groups → `beacon-sg` → Delete (allowed
   once nothing uses it).
8. **IAM:** IAM → Roles → `beacon-ec2-logs` → Delete (the inline policy goes
   with it; delete the instance profile of the same name if it remains).
9. **Key pair:** EC2 → Key pairs → delete `beacon-key`, and delete the `.pem`
   from your laptop.
10. **Budget:** keep it. It is free and it is what would have caught a forgotten
    instance.

---

## Next

- `docs/demo-script.md` — the two-minute interview walkthrough
- `README.md` → *Security and cost notes* — what this deployment does and does
  not protect
- Optional: a manual-trigger GitHub Actions workflow that redeploys on demand
  over SSH. It is not included by default (it needs a deploy key in GitHub
  secrets and a decision about how much automation you want on a demo).
