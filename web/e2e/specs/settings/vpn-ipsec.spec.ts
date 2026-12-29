/**
 * Tunnels with IPsec: what the form asks for, what the server is sent, and how the page
 * says what's wrong. The stand-in for the server hides what's secret like the real one.
 */
import type { Page, Route } from "@playwright/test";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";

type Body = Record<string, unknown>;

const TUNNEL = {
  ...{ name: "shop", type: "ipsec", allowed_ips: ["192.168.50.0/24"] },
  ...{ server: "vpn.example.com", version: "ikev1", sign_in: "user" },
  ...{ username: "cam", local_id: "home", remote_id: null, address: null },
  ...{ dh_group: 2, pfs: false, aggressive: true, autostart: true },
  ...{ has_shared_key: true, has_password: true, has_ca_certificate: false },
  endpoint: "vpn.example.com",
};
const CONNECTED = {
  ...{ up: true, connected: true, latest_handshake: 1_700_000_000 },
  ...{ rx_bytes: 5_000_000, tx_bytes: 9000, tunnel_address: "10.9.0.2" },
};

class VpnServer {
  readonly sent: [what: string, body: Body][] = [];
  tunnels: Body[] = [];
  status: Body = { up: false, connected: false };
  refusal: Body | null = null;

  async install(page: Page) {
    await page.route(/\/api\/vpn\//, (route) => this.answer(route));
  }

  private async answer(route: Route) {
    const request = route.request();
    const path = new URL(request.url()).pathname.split("/vpn/")[1];
    const works = { supported: true, reasons: [], reason_details: [] };

    if (path === "status") {
      const types = { wireguard: works, openvpn: works, ipsec: works };
      await route.fulfill({
        json: { ...works, net_admin: true, tools: {}, types },
      });
    } else if (request.method() === "GET") {
      await route.fulfill({
        json: this.tunnels.map((tunnel) => ({
          ...tunnel,
          status: this.status,
        })),
      });
    } else {
      this.sent.push([
        `${request.method()} ${path}`,
        (request.postDataJSON() as Body) ?? {},
      ]);

      if (this.refusal) {
        await route.fulfill({ status: 400, json: this.refusal });
      } else {
        if (path === "tunnels/ipsec") {
          this.tunnels.push(TUNNEL);
        }

        await route.fulfill({ json: { success: true, tunnel: TUNNEL } });
      }
    }
  }
}

async function openTunnels(app: FrigateApp, change?: (vpn: VpnServer) => void) {
  const vpn = new VpnServer();
  change?.(vpn);
  await app.installDefaults();
  await vpn.install(app.page);
  await app.goto("/settings?page=vpnTunnels");
  return { page: app.page, vpn };
}

/** Choose something in a list that opens. */
async function choose(page: Page, field: string, option: string | RegExp) {
  await page.getByRole("combobox", { name: field }).click();
  await page.getByRole("option", { name: option }).click();
}

/** Nothing on the page may be wider than the screen. */
async function expectToFit(page: Page) {
  // on phones, it slides in first
  await expect
    .poll(() =>
      page.evaluate(() =>
        [...document.querySelectorAll("input, button, textarea, p, label")]
          .map((part) => part.getBoundingClientRect())
          .filter(({ width }) => width > 0)
          .every(({ right }) => right <= window.innerWidth + 1),
      ),
    )
    .toBe(true);
}

test.describe("Tunnels with IPsec @high @mobile", () => {
  test("need little more than a server and a key", async ({ frigateApp }) => {
    const { page, vpn } = await openTunnels(frigateApp);
    await page.getByRole("button", { name: "Add VPN tunnel" }).click();
    await page.getByText("IPsec", { exact: true }).click();
    const create = page.getByRole("button", { name: "Save tunnel" });
    await expect(create).toBeDisabled();
    await page.getByLabel("Name", { exact: true }).fill("shop");
    await page
      .getByLabel("VPN server", { exact: true })
      .fill(" vpn.example.com ");
    await page.getByLabel("Shared key").fill("lab key");
    await expect(create).toBeDisabled();
    await page.getByLabel("Camera subnets").fill("192.168.50.0/24");
    await expectToFit(page);
    await create.click();
    await expect(page.getByText("vpn.example.com")).toBeVisible();

    const [[what, body]] = vpn.sent;
    expect(what).toBe("POST tunnels/ipsec");
    expect(body).toMatchObject({
      ...{ name: "shop", server: "vpn.example.com", version: "ikev2" },
      ...{ sign_in: "key", shared_key: "lab key", address: null, pfs: true },
      ...{ dh_group: null, aggressive: false },
      allowed_ips: ["192.168.50.0/24"],
    });
    expect(body).not.toHaveProperty("password");
  });

  test("ask only for what the way to sign in needs", async ({ frigateApp }) => {
    const { page, vpn } = await openTunnels(frigateApp);
    await page.getByRole("button", { name: "Add VPN tunnel" }).click();
    await page.getByText("IPsec", { exact: true }).click();
    const key = page.getByLabel("Shared key");
    const certificate = page.getByLabel("Certificate authority (optional)");
    await expect(key).toBeVisible();
    await expect(certificate).toHaveCount(0);
    await choose(page, "Sign in with", "Username and password");
    await expect(key).toHaveCount(0);
    await expect(certificate).toBeVisible();
    await choose(page, "Protocol", /IKEv1/);
    await expect(key).toBeVisible();
    await expect(certificate).toHaveCount(0);

    await page.getByRole("button", { name: "More settings" }).click();
    await choose(page, "Diffie-Hellman group", "Group 2 (old, weak)");
    await page.getByLabel("Perfect forward secrecy (PFS)").click();
    await page.getByLabel("Aggressive mode").click();
    await page.getByLabel("Own ID").fill("home");
    await expectToFit(page);

    await page.getByLabel("Name", { exact: true }).fill("shop");
    await page.getByLabel("VPN server", { exact: true }).fill("203.0.113.5");
    await key.fill("k");
    await page.getByLabel("Username").fill("cam");
    await page.getByLabel("Password").fill("pw");
    await page.getByLabel("Camera subnets").fill("192.168.50.0/24");
    vpn.refusal = {
      ...{ success: false, message: "?", code: "ipsec_server_in_subnet" },
      params: { server: "192.168.50.1" },
    };
    await page.getByRole("button", { name: "Save tunnel" }).click();
    await expect(
      page.getByText(
        "The VPN server 192.168.50.1 can't be in one of the camera subnets.",
      ),
    ).toBeVisible();
    expect(vpn.sent[0][1]).toMatchObject({
      ...{ version: "ikev1", sign_in: "user", shared_key: "k", pfs: false },
      ...{ username: "cam", password: "pw", dh_group: 2, aggressive: true },
      local_id: "home",
    });
  });

  test("can be changed without the secrets", async ({ frigateApp }) => {
    const { page, vpn } = await openTunnels(frigateApp, (vpn) => {
      vpn.tunnels = [TUNNEL];
    });
    await page.getByRole("button", { name: /^Edit/ }).click();
    await expect(page.getByLabel("Own ID")).toHaveValue("home");
    await expect(page.getByLabel("Shared key")).toHaveValue("");
    await expect(
      page.getByText("Leave blank to keep the saved key."),
    ).toBeVisible();
    const server = page.getByLabel("VPN server", { exact: true });
    const save = page.getByRole("button", { name: "Save", exact: true });
    await server.fill("");
    await expect(save).toBeDisabled();
    await server.fill("new.example.com");
    await expectToFit(page);
    await save.click();
    await expect(server).toHaveCount(0);
    const [[what, { ipsec }]] = vpn.sent;
    expect(what).toBe("PUT tunnels/shop");
    expect(ipsec).toMatchObject({
      ...{ server: "new.example.com", dh_group: 2, pfs: false },
      ...{ aggressive: true, username: "cam", remote_id: null },
    });
    expect(ipsec).not.toHaveProperty("shared_key");
    expect(ipsec).not.toHaveProperty("password");
  });

  test("tell since when they are connected, or why not", async ({
    frigateApp,
  }) => {
    const { page, vpn } = await openTunnels(frigateApp, (vpn) => {
      vpn.tunnels = [TUNNEL];
      vpn.status = CONNECTED;
    });
    await expect(page.getByText("Connected", { exact: true })).toBeVisible();
    await expect(page.getByText(/10\.9\.0\.2/)).toBeVisible();
    // it has no key that the other side would need to know
    await expect(page.getByText(/public key/i)).toHaveCount(0);

    vpn.status = {
      ...{ up: true, connected: false, problem: "No answer" },
      problem_details: { code: "ipsec_no_answer", params: {} },
    };
    await frigateApp.goto("/settings?page=vpnTunnels");
    await expect(page.getByText(/The VPN server doesn't answer/)).toBeVisible();
    await expect(page.getByText("Connecting…", { exact: true })).toBeVisible();
    await expectToFit(page);
  });
});
