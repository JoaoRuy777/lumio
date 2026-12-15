import { describe, expect, it } from "vitest";
import { decodeMap, encodeMap, type MapCto, type MapCustomer, type MapWire } from "../api";

const c = (id: string, extra: Partial<MapCustomer> = {}): MapCustomer => ({
  id, name: `Cliente ${id}`, phone: null, lat: -22.2, lon: -49.9, state: "online", olt_id: "o1", olt_name: "OLT 1",
  pon: "0/1/0", district: "Centro", ticket_id: null, cto_id: null, cto_name: null, ...extra,
});

describe("formato do /map em colunas", () => {
  it("remonta os clientes a partir das colunas", () => {
    const wire: MapWire = {
      olts: [],
      ctos: { id: [] },
      customers: {
        id: ["a", "b"], name: ["Ana", "Bia"], phone: ["(14) 9", null], lat: [-22.1, -22.2], lon: [-49.1, -49.2],
        state: { v: ["online", "offline"], i: [0, 1] }, olt_id: { v: ["o1"], i: [0, 0] }, olt_name: { v: ["OLT 1"], i: [0, 0] },
        pon: { v: ["0/1/0", null], i: [0, 1] }, district: { v: ["Centro"], i: [0, 0] }, ticket_id: { v: [null, "t1"], i: [0, 1] },
        cto_id: { v: [null], i: [0, 0] }, cto_name: { v: [null], i: [0, 0] },
      },
    };
    const { customers, ctos } = decodeMap(wire);
    expect(ctos).toEqual([]);
    expect(customers).toEqual([
      { id: "a", name: "Ana", phone: "(14) 9", lat: -22.1, lon: -49.1, state: "online", olt_id: "o1", olt_name: "OLT 1", pon: "0/1/0",
        district: "Centro", ticket_id: null, cto_id: null, cto_name: null },
      { id: "b", name: "Bia", phone: null, lat: -22.2, lon: -49.2, state: "offline", olt_id: "o1", olt_name: "OLT 1", pon: null,
        district: "Centro", ticket_id: "t1", cto_id: null, cto_name: null },
    ]);
  });

  it("encodeMap e decodeMap são inversos e repetem cada valor uma vez só", () => {
    const cto: MapCto = {
      id: "k1", name: "C001", olt_id: null, olt_name: null, pon: null, splitter: null, ports: 8, used: 2, free: 6, online: 2,
      offline: 0, state: "ok", lat: -22.2, lon: -49.9, address: "Rua A", ticket_id: null,
    };
    const data = {
      olts: [],
      ctos: [cto, { ...cto, id: "k2", name: "C002", state: "down" as const }],
      customers: [c("1"), c("2", { state: "offline", ticket_id: "t9" }), c("3", { district: "Fragata" })],
    };
    const wire = encodeMap(data);
    expect(wire.customers.district).toEqual({ v: ["Centro", "Fragata"], i: [0, 0, 1] });
    expect((wire.customers.olt_name as { v: unknown[] }).v).toEqual(["OLT 1"]);
    expect(wire.ctos.state).toEqual({ v: ["ok", "down"], i: [0, 1] });
    expect(decodeMap(wire)).toEqual(data);
  });
});
