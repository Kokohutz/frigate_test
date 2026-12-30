---
id: vpn
title: Remote cameras over VPN
---

import NavPath from "@site/src/components/NavPath";

# Remote cameras over VPN

Frigate can reach cameras on another network, such as a second building, a shop or a relative's house, through a WireGuard, OpenVPN or IPsec tunnel that it manages itself. You don't need a site-to-site VPN on your router or port forwarding at the remote end.

A tunnel only carries traffic for the camera subnets you list. Everything else, including Frigate's own internet traffic, keeps using the normal network.

## Requirements

Tunnels need one extra capability in the container. `privileged` is **not** required:

```yaml
services:
  frigate:
    cap_add:
      - NET_ADMIN
    devices:
      - /dev/net/tun:/dev/net/tun # OpenVPN, IPsec, and WireGuard without a kernel module
```

- **`NET_ADMIN`** lets Frigate create the tunnel interface, its routes and its firewall rules.
- **`/dev/net/tun`** is needed for OpenVPN and IPsec. WireGuard uses the host kernel's WireGuard module when there is one (Linux 5.6 and newer); on older kernels, as in many NAS, it uses the bundled `wireguard-go`, which needs `/dev/net/tun`, too.

Without these, <NavPath path="Settings > Global configuration > VPN tunnels" /> says what is missing, shows these lines to copy, and the tunnel controls are disabled.

:::warning

VPN tunnels do not work with Docker's `user:` option. Frigate runs unprivileged inside the container, and a small root service, `vpn-helper`, applies the tunnels for it. With `user:` the whole container runs unprivileged and nothing can create the interface. See [Running as a non-root user](non_root.md).

:::

## Adding a tunnel

Open <NavPath path="Settings > Global configuration > VPN tunnels" /> and click **Add tunnel**. Choose the type that the remote network's router or VPN server offers.

### WireGuard

You can either import a `wg-quick` style `.conf` file from the remote router, or fill in the fields:

| Field                | Description                                                                                                                                           |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| Tunnel address       | This side's address inside the tunnel, e.g. `10.8.0.2/32`.                                                                                            |
| Server public key    | The remote WireGuard server's public key.                                                                                                             |
| Endpoint             | The remote server's `host:port`, e.g. `vpn.example.com:51820`.                                                                                        |
| Camera subnets       | The remote networks the cameras are on, e.g. `192.168.50.0/24`. Only these go through the tunnel. Full-tunnel routes such as `0.0.0.0/0` are refused. |
| Private key          | Frigate can generate a key pair for you. Add the shown public key as a peer on the remote server.                                                     |
| Pre-shared key       | Optional, if the server uses one.                                                                                                                     |
| Persistent keepalive | Seconds between keepalive packets (default 25). Keeps the tunnel open through NAT, since the remote side cannot start a connection to Frigate.        |

Frigate never runs `wg-quick` and never executes commands from a config file, so an import with `PreUp`, `PostUp`, `PreDown` or `PostDown` hooks is refused; remove those lines first. `DNS`, `ListenPort`, `Table` and `FwMark` are dropped with a warning. If the imported `AllowedIPs` is a full tunnel (`0.0.0.0/0`), it is removed and you are asked for the camera subnets instead.

### OpenVPN

Upload the `.ovpn` profile from the remote router or VPN provider. Frigate shows what it found before saving:

- **Credentials.** If the profile contains `auth-user-pass`, enter the username and password. They are stored with the tunnel and passed to OpenVPN on stdin together with the profile, never in a file or on a command line. A profile with the credentials embedded in an `<auth-user-pass>` block is refused; enter them in the form instead.
- **Camera subnets.** Routes pushed by the server, including `redirect-gateway`, are ignored. List the remote camera networks yourself; only those are routed through the tunnel.
- **Warnings.** Options that are safe to drop are removed and listed.

Only **routed (`dev tun`) client** profiles are supported. Bridged (`tap`) profiles are refused.

Profiles are rebuilt from an allowlist of connection, TLS, cipher and keepalive options before OpenVPN sees them:

- Script hooks (`up`, `down`, `route-up`, `tls-verify`, `auth-user-pass-verify`, `script-security` and similar) are dropped. OpenVPN always runs with `--script-security 1`.
- Certificates and keys must be **inline** (`<ca>…</ca>`, `<cert>`, `<key>`, `<tls-auth>`, `<tls-crypt>`, `<pkcs12>` and similar). Directives that read a file from disk, such as `ca /etc/ca.crt`, are refused.
- Options that would write files, open a management interface or change the process (`log`, `management`, `plugin`, `daemon`, `cd`, `chroot` and similar) are refused with the line number.

### IPsec

Many routers and firewalls offer IPsec, often under the name **site-to-site**, **LAN-to-LAN**, **IKEv2**, or **mobile client** VPN. The fields are:

| Field | Description |
| --- | --- |
| VPN server | The public address of the router at the other site. |
| Protocol | **IKEv2**, unless the router only offers IKEv1. |
| Sign in with | **Shared key** (also called pre-shared key or PSK), or **Username and password**. With IKEv1, a username and password come on top of the shared key (XAuth). |
| Certificate authority | Only for a username and password with IKEv2, where the VPN server proves who it is with a certificate. Leave it blank if that certificate is from a public authority. |
| Address of this side | Leave it blank if the VPN server gives out addresses, as it does for mobile clients. For a site-to-site VPN, enter an unused address of the network that the other side has for this site, e.g. `192.168.5.10/24`. |
| Camera subnets | The remote networks the cameras are on, e.g. `192.168.50.0/24`. They have to match what the other side allows. |

**More settings** has what only some routers need: the IDs of both sides, the Diffie-Hellman group, perfect forward secrecy (PFS), and the aggressive mode of IKEv1. Frigate offers AES with 128 or 256 bits, and SHA-1, SHA-2 or AES-GCM, for both phases. The old Diffie-Hellman groups 2 and 5 are only offered if you choose them.

For a site-to-site VPN, make up a small network for Frigate on the router at the other end, for example:

1. On the router, add a site-to-site tunnel with a shared key. As the **remote network**, enter `192.168.5.0/24`, or any other network that neither site uses. As the **local network**, choose the one the cameras are on.
2. If the router wants to know the address of the other side, and yours changes, allow any address, and tell the two apart by ID. Enter the same ID in Frigate under **More settings** > **Own ID**.
3. In Frigate, enter `192.168.5.10/24` as the **Address of this side**.

If something doesn't match, the tunnel says what: a wrong key, no encryption in common, or subnets that the other side doesn't know. If the other side can't be reached for a while, Frigate keeps trying. Meanwhile, nothing for the camera subnets leaves this machine.

Good to know:

- **The encryption runs inside the container** and not in the kernel of the host. That works on any host, also if it has no IPsec itself, but takes somewhat more CPU than WireGuard. If your router offers both, choose WireGuard.
- **L2TP over IPsec isn't supported**, and neither is signing in with a client certificate. Choose IKEv2 or a site-to-site VPN on the router instead.
- **Outgoing UDP** on the ports 500 and 4500 must be allowed.

## Adding a camera behind a tunnel

In the Add Camera wizard, choose **Remote network via VPN** under **Camera Network**, pick the tunnel, and enter the camera's address _on the remote network_, e.g. `192.168.50.20`. If you don't know the address, click **Look for cameras** after picking the tunnel, and Frigate [searches the network behind it](cameras.md#finding-cameras-in-your-network). The wizard warns you if the address is not inside one of the tunnel's camera subnets.

**Test stream port** (or **Test ONVIF port** when probing) opens a TCP connection to the camera through the tunnel, so you can check reachability before testing the stream itself.

The wizard turns on **Start automatically** for the tunnel, so it comes back up whenever Frigate restarts. Cameras need no VPN-specific configuration: once the tunnel is up, the camera's ordinary `rtsp://` URL is routed through it.

## Security

- **Outbound only.** Before a tunnel interface comes up, Frigate installs firewall rules that drop any connection _initiated_ from the remote side. Devices on the remote network can answer Frigate, but cannot open connections to Frigate's ports, including the internal API on port 5000. Frigate tries out which version of `iptables` works with the host's kernel, and uses `iptables-legacy` on old ones without nf_tables. The log of `vpn-helper` says which one it is. If the firewall cannot be installed, the tunnel is not started. IPv6 camera subnets also need `ip6tables`.
- **Split tunnel only.** Full-tunnel routes are rejected for all types, so a tunnel can never take over Frigate's default route.
- **No hooks.** Frigate configures WireGuard with `ip` and `wg` directly, never `wg-quick`, rebuilds OpenVPN profiles from an allowlist, and gives IPsec only the settings of the form, so nothing in a config file can run a command.
- **Secrets stay on disk.** Tunnels are stored in `/config/vpn/tunnels.json` with mode `0600`. Private keys, pre-shared keys and passwords are passed to `wg` and `openvpn` over stdin, and to strongSwan over its control socket. They are never logged, and are never returned by the API. Back this file up like a password.
- **Narrow helper.** Requests to the root `vpn-helper` name a tunnel and never carry configuration. The helper reads the tunnel from `tunnels.json` itself and validates it again with the same rules as the API.
- **Admin only.** Creating, editing, starting and stopping tunnels requires the `admin` role.

## Troubleshooting

| Message                                                | What to do                                                                                                                                                                                                                             |
| ------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The container lacks the NET_ADMIN capability           | Add the `cap_add` and `devices` entries shown above and recreate the container.                                                                                                                                                                                 |
| OpenVPN, IPsec or WireGuard needs /dev/net/tun                             | Add the `devices` entry shown above and recreate the container.                                                                                                                                                                        |
| The host kernel has no WireGuard support | The host kernel is older than 5.6 and has no `wireguard` module, and the image is an old one without `wireguard-go`. Update Frigate. |
| The firewall doesn't work on this host | Neither `iptables` nor `iptables-legacy` can be used, so no tunnel is started. Load the modules `iptable_filter` and `xt_conntrack` on the host, and `ip6table_filter` if the message is about `ip6tables`. |
| The vpn-helper service is not running                  | The container runs with Docker's `user:` option, or the helper failed to start. Check `docker logs` for lines starting with `vpn-helper`.                                                                                              |
| OpenVPN could not connect: authentication failed       | The server rejected the username or password. Edit the tunnel and enter them again.                                                                                                                                                    |
| The other side refused the sign-in (IPsec) | The shared key, the password or one of the IDs is wrong. Some routers also answer like that if they expect another address of this side. |
| The two sides have no encryption in common (IPsec) | Choose the Diffie-Hellman group that the router shows, or turn PFS on or off like there. |
| The other side doesn't know these subnets (IPsec) | The camera subnets and the address of this side must match the networks in the router's settings. |
| The VPN server doesn't answer (IPsec) | Check its address, and that its firewall lets UDP ports 500 and 4500 in. If the other side is behind another router, both ports have to be forwarded. |
| … overlaps …, which is already routed through tunnel … | Two tunnels cannot route the same addresses. Narrow one of the subnets, e.g. to the camera's `/32`, or use different subnets at each site.                                                                                             |
| WireGuard tunnel is up but has no handshake            | Check the endpoint, and that the remote server lists this tunnel's public key as a peer with this tunnel's address in its `AllowedIPs`. Outbound UDP to the endpoint port must be allowed.                                             |
| Camera not reachable, but the tunnel is connected      | Check that the camera's address is inside one of the tunnel's camera subnets. The remote VPN server must also forward between the tunnel and the camera LAN; OpenVPN servers may need an `iroute` or a NAT rule for the tunnel subnet. |
