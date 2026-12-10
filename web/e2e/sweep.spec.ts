// Varredura visual: entra em todas as telas (claro/escuro, computador/celular, com o
// assistente aberto) e aponta erro no console, requisição com erro, rolagem lateral e
// qualquer coisa por cima do painel do assistente. Fotos em test-results/varredura.
//   LUMIO_URL=http://localhost:3000 SIMULATOR_URL=http://localhost:18080 npx playwright test sweep
import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";

const SIMULATOR = process.env.SIMULATOR_URL ?? "http://localhost:8080";
const OUT = "test-results/varredura";
const problems: string[] = [];

async function api(page: Page, method: string, path: string, body?: unknown) {
  return page.evaluate(
    async ([method, path, body]) => {
      const token = localStorage.getItem("lumio.token");
      const r = await fetch(`/api${path}`, {
        method,
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      return { status: r.status, json: r.status === 204 ? null : await r.json().catch(() => null) };
    },
    [method, path, body] as const,
  );
}

/** Algum elemento fora do painel aparece por cima dele? */
async function overAssistant(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const panel = document.querySelector('[aria-label="Assistente de IA"]') as HTMLElement | null;
    if (!panel) return ["painel do assistente não encontrado"];
    const r = panel.getBoundingClientRect();
    const found = new Set<string>();
    for (let x = r.left + 8; x < r.right - 4; x += 40) {
      for (let y = r.top + 8; y < r.bottom - 4; y += 40) {
        const el = document.elementFromPoint(x, y);
        if (el && !panel.contains(el)) {
          found.add(`${el.tagName.toLowerCase()}.${String(el.className).slice(0, 80)}`);
        }
      }
    }
    return [...found];
  });
}

test("varredura de todas as telas", async ({ page, request }) => {
  test.setTimeout(900_000);
  fs.mkdirSync(OUT, { recursive: true });
  let where = "";
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(`[${where}] console: ${m.text().slice(0, 200)}`);
  });
  page.on("pageerror", (e) => problems.push(`[${where}] erro JS: ${e.message.slice(0, 200)}`));
  page.on("response", (r) => {
    const url = r.url();
    if (r.status() >= 400 && url.includes("/api/") && !url.includes("/test-connection")) {
      problems.push(`[${where}] HTTP ${r.status()} ${r.request().method()} ${url.replace(/^https?:\/\/[^/]+/, "")}`);
    }
  });

  // conta nova, 2 OLTs (Huawei e Fiberhome), clientes com coordenada
  await page.goto("/");
  await page.getByRole("button", { name: "Criar conta" }).click();
  await page.getByLabel("Empresa (provedor)").fill("Provedor Varredura");
  await page.getByLabel("Seu nome").fill("Ana Operadora");
  await page.getByLabel("E-mail").fill(`varredura-${Date.now()}@e2e.lumio.com.br`);
  await page.getByLabel("Senha").fill("senha-forte-123");
  await page.getByRole("button", { name: "Criar conta" }).click();
  await expect(page.getByRole("link", { name: "Cadastrar OLT" })).toBeVisible();
  for (const [name, port] of [["HW - CENTRO", 16101], ["FH - ZONA LESTE", 16106]] as const) {
    const r = await api(page, "POST", "/olts", { name, host: "simulator", snmp_port: port, community: "public",
      status_interval_s: 30, optical_interval_s: 60, enabled: true });
    expect(r.status, JSON.stringify(r.json)).toBe(201);
  }
  // espera a primeira coleta (o coletor relê o cadastro a cada 30 s)
  await expect.poll(async () => (await api(page, "GET", "/onus?limit=500")).json?.total ?? 0, { timeout: 150_000 }).toBeGreaterThan(90);
  const onus = (await api(page, "GET", "/onus?limit=500")).json.items as { id: string; serial: string; pon_id: string }[];
  const csv = ["serial;nome;telefone;endereco;bairro;latitude;longitude"]
    .concat(onus.slice(0, 60).map((o, i) =>
      `${o.serial};Cliente ${i + 1};(14) 99999-${String(1000 + i)};Rua ${i + 1}, ${10 * i};${i % 2 ? "Centro" : "Zona Leste"};${(-22.21 - (i % 8) * 0.004).toFixed(5)};${(-49.94 - Math.floor(i / 8) * 0.004).toFixed(5)}`))
    .join("\n");
  expect((await api(page, "POST", "/customers/import", { csv })).status).toBe(200);
  // uma falha para ter alarme aberto
  await request.post(`${SIMULATOR}/scenarios`, { data: { type: "fiber_cut", olt: "olt-centro", pon: "0/1/2" } });
  await page.waitForTimeout(8_000);

  const olts = (await api(page, "GET", "/olts")).json.items as { id: string }[];
  const pons = (await api(page, "GET", `/olts/${olts[0].id}/pons`)).json as { id: string }[];
  const alarms = (await api(page, "GET", "/alarms")).json;
  const alarmId = (alarms.items ?? alarms)[0]?.id;
  const routes = [
    "/", "/olts", `/olts/${olts[0].id}`, `/olts/${olts[1].id}`, `/pons/${pons[0].id}`, "/onus", `/onus/${onus[0].id}`,
    "/mapa", "/manutencao", "/migracoes", "/scripts-olt", "/clientes", "/ctos", "/alarms",
    ...(alarmId ? [`/alarms/${alarmId}`] : []), "/reports", "/sinal-piorando", "/mensagens", "/notifications",
    "/users", "/conta", "/auditoria",
  ];

  for (const [vw, vh, device] of [[1440, 900, "pc"], [390, 844, "celular"]] as const) {
    await page.setViewportSize({ width: vw, height: vh });
    for (const theme of ["light", "dark"] as const) {
      await page.evaluate((t) => localStorage.setItem("lumio-theme", t), theme);
      for (const route of routes) {
        where = `${device}/${theme} ${route}`;
        await page.goto(route);
        await page.waitForTimeout(2_500);
        const slug = `${device}-${theme}${route.replace(/[/:]+/g, "_").slice(0, 40) || "_inicio"}`;
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        if (overflow > 1) problems.push(`[${where}] rolagem lateral: ${overflow}px a mais que a tela`);
        await page.screenshot({ path: `${OUT}/${slug}.png`, fullPage: device === "pc" });
        if (theme === "light" || route === "/") {
          const open = page.getByRole("button", { name: "Abrir assistente de IA" });
          if (await open.isVisible()) {
            await open.click();
            await page.waitForTimeout(600);
            for (const el of await overAssistant(page)) problems.push(`[${where}] por cima do assistente: ${el}`);
            await page.screenshot({ path: `${OUT}/${slug}-assistente.png` });
            await page.keyboard.press("Escape");
            const close = page.getByRole("button", { name: "Fechar assistente" });
            if (await close.isVisible()) await close.click();
          } else {
            problems.push(`[${where}] botão do assistente não está visível`);
          }
        }
      }
    }
  }
  await request.post(`${SIMULATOR}/scenarios`, { data: { type: "reset" } });
  fs.writeFileSync(`${OUT}/problemas.txt`, [...new Set(problems)].join("\n") + "\n");
  console.log(`\n${new Set(problems).size} problemas (lista em ${OUT}/problemas.txt)`);
});
