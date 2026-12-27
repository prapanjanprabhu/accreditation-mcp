# Hosting accreditation-mcp for claude.ai (web and mobile)

Read this only if you need the server on claude.ai. **For one person or a few faculty, use Claude Desktop
instead** (see the README): nothing leaves your computer. Hosting puts student marks on a server you
must keep secure.

## Why hosting is needed

claude.ai connects to a custom connector from Anthropic's cloud, not from your computer. The server
must therefore be reachable on the public internet, over HTTPS. A server on localhost, a college LAN
or a VPN will not work.

## What the server does for you

| Protection | How |
|---|---|
| Login | Every request needs the API key, as `Authorization: Bearer <key>` or `X-API-Key: <key>`. Wrong or missing key: HTTP 401. |
| Refuses to start open | `--http` on a non-local address without a key exits with an error (override: `--no-auth`, trusted network only). |
| Host check | Only host names you list with `--allowed-host` (plus localhost) are accepted. Others get HTTP 421. |
| File jail | `ACCREDITATION_MCP_ROOT` stops tools reading or writing outside one folder. `--http` will not start without it (override: `--no-root`). |
| Health check | `GET /health` returns `ok` without a key and reveals nothing else. |

HTTPS is **not** done by the server. Put a reverse proxy in front (Caddy below). Without HTTPS the key
and the marks travel in clear text.

## Steps (Ubuntu 22.04+ cloud VM, domain `nba.example.edu` pointing at it)

1. **Install**

   ```bash
   sudo apt update && sudo apt install -y python3-venv python3-pip caddy
   sudo useradd -r -m -d /srv/nba nba
   sudo -u nba python3 -m venv /srv/nba/venv
   sudo -u nba /srv/nba/venv/bin/pip install "accreditation-mcp[documents] @ git+https://github.com/prapanjanprabhu/accreditation-mcp.git"
   ```

2. **Create the API key** and keep it in a file only the service can read:

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))" | sudo -u nba tee /srv/nba/api_key >/dev/null
   sudo chmod 600 /srv/nba/api_key
   sudo cat /srv/nba/api_key        # you will paste this into claude.ai; store it in a password manager
   ```

3. **Run as a service**: `/etc/systemd/system/accreditation-mcp.service`

   ```ini
   [Unit]
   Description=accreditation-mcp
   After=network.target

   [Service]
   User=nba
   Environment=ACCREDITATION_MCP_ROOT=/srv/nba/data
   Environment=ACCREDITATION_MCP_API_KEY_FILE=/srv/nba/api_key
   ExecStart=/srv/nba/venv/bin/accreditation-mcp --http --host 127.0.0.1 --port 8765 --allowed-host nba.example.edu
   Restart=on-failure
   NoNewPrivileges=true
   ProtectSystem=strict
   ReadWritePaths=/srv/nba/data

   [Install]
   WantedBy=multi-user.target
   ```

   ```bash
   sudo -u nba mkdir -p /srv/nba/data
   sudo systemctl daemon-reload && sudo systemctl enable --now accreditation-mcp
   ```

   The app listens on 127.0.0.1 only; the proxy is the sole public entry.

4. **HTTPS**: `/etc/caddy/Caddyfile` (Caddy gets and renews the certificate itself)

   ```
   nba.example.edu {
       reverse_proxy 127.0.0.1:8765
   }
   ```

   ```bash
   sudo systemctl reload caddy
   sudo ufw allow 80,443/tcp && sudo ufw allow OpenSSH && sudo ufw enable   # keep port 8765 closed
   ```

5. **Test from your own computer**

   ```bash
   curl -s https://nba.example.edu/health                       # ok
   curl -s -o /dev/null -w "%{http_code}\n" -X POST https://nba.example.edu/mcp   # 401
   ```

6. **Add it to claude.ai**: Settings → Connectors → **+ Add** → **Add custom connector**. Name it
   `Accreditation`, URL `https://nba.example.edu/mcp`. Where the form offers a way to send a key as a
   request header, enter `Authorization` with the value `Bearer <your key>`. On Team or Enterprise plans
   only an Owner can add it for everyone. Free plans allow one custom connector.

   If your claude.ai plan or the connector form only offers OAuth sign-in and no header option, this
   key login will not connect from there. Check the current form first. In that case use Claude
   Desktop, or add OAuth to the server.

7. **Put course workbooks on the server** under `/srv/nba/data` (for example with `scp`), then refer to
   them in chat as `/srv/nba/data/CS3401_small`. Relative paths such as `CS3401_small` also work.

## Operating it safely

- Marks are personal data about students. Get your institution's approval before hosting them.
- Rotate the key if it is ever shared or leaked: write a new one to `/srv/nba/api_key`, then
  `sudo systemctl restart accreditation-mcp` and update the connector.
- Keys are compared in constant time and never written to the server log. Your reverse proxy may log
  request headers if you configure it to; leave that off.
- One shared key means everyone with it sees every file in the data folder. Per-user logins would need
  OAuth, which this server does not provide.
- Back up `/srv/nba/data`; keep the OS patched (`unattended-upgrades`).
