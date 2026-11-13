# Remote Access Experiment: Cloudflare Quick Tunnel

The gateway is designed to work only on the local network. This experiment
looks at the obvious next question: how could the owner check the dashboard
from outside the house without opening ports on the router?

It uses a Cloudflare Quick Tunnel. `cloudflared` makes an outbound connection
to Cloudflare and gives back a temporary `trycloudflare.com` HTTPS address that
forwards to the local gateway. No Cloudflare account, domain or router changes
are needed, and the address stops working when `cloudflared` is stopped.

It can be run on a laptop with `tools/simulate_nodes.py` standing in for the
two ESP32 nodes, so no hardware is needed.

## Run It (Windows)

Run each step in its own terminal, from the repository root.

1. Start the gateway:

   ```powershell
   py -m venv .venv
   .venv\Scripts\activate
   pip install -r pi-live\requirements.txt
   cd pi-live
   uvicorn app:app --port 8001
   ```

2. Start the simulated nodes:

   ```powershell
   py tools\simulate_nodes.py
   ```

   Check `http://localhost:8001/dashboard` in a browser on the laptop.

3. Install `cloudflared` (once) and start the tunnel, restricted to your own
   email address:

   ```powershell
   winget install --id Cloudflare.cloudflared
   cloudflared tunnel --url http://localhost:8001 --allowed-mail you@example.com
   ```

   Open the printed `https://<random-words>.trycloudflare.com/dashboard`
   address on a phone using mobile data. Cloudflare asks for the email
   address and sends a one-time code before the dashboard loads.

   If `--allowed-mail` is not recognised, update `cloudflared` first
   (`winget upgrade --id Cloudflare.cloudflared`). Do not run the tunnel
   without it (see below).

To test the stale-node alert remotely, restart the simulator with
`py tools\simulate_nodes.py --stop-node2-after 60`. Node 2 stops sending after
a minute and the dashboard raises a stale alert about 30 seconds later.

On the Pi the same tunnel command works with the gateway's existing service on
port 8001.

## Why the Email Restriction Is Required

The gateway API has no authentication (see Security and Privacy Notes in the
README). Without `--allowed-mail`, anyone who found the tunnel address could
read the readings, post fake telemetry and acknowledge alerts.

## Trade-off With Local-First

Readings are still collected, processed and stored only on the gateway. The
tunnel adds a path through Cloudflare's network for remote viewing, so while
it is running Cloudflare sits between the viewer and the gateway and the
gateway is no longer reachable only from the home network. That is why this is
an opt-in experiment rather than part of the default install.

## Limits of Quick Tunnels

- Temporary: a new random address each run, and no uptime guarantee.
- Intended for testing, not permanent remote access. A named tunnel with a
  Cloudflare account and domain would be the next step.
- No Server-Sent Events. This does not affect the dashboard, which polls the
  API every 5 seconds.
