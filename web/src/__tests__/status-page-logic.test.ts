import { describe, expect, it } from "vitest";
import { availability, days, downMinutes, mergeEvents, searchAreas, type Area } from "../statusPage";

const t = (h: number, m = 0) => new Date(2026, 11, 18, h, m).toISOString();

describe("contas da página de status", () => {
  it("junta ocorrências do mesmo tipo que começam até 3 min uma da outra", () => {
    const ev = mergeEvents([
      { kind: "pon_fiber_cut", since: t(10, 0), until: t(11), places: [1] },
      { kind: "pon_fiber_cut", since: t(10, 2), until: t(12), places: [2, 1] },
      { kind: "olt_unreachable", since: t(10, 1), until: t(10, 30), places: [3] },
      { kind: "pon_fiber_cut", since: t(14), until: null, places: [4] },
    ]);
    expect(ev.map((e) => [e.kind, e.places, e.until])).toEqual([
      ["pon_fiber_cut", [1, 2], t(12)],
      ["olt_unreachable", [3], t(10, 30)],
      ["pon_fiber_cut", [4], null],
    ]);
  });

  it("procura sem acento, em qualquer ordem, e põe primeiro o que começa com o texto", () => {
    const areas: Area[] = [
      { id: 0, city: "Marília", district: "Jardim Aeroporto" },
      { id: 1, city: "Marília", district: "Aeroporto" },
      { id: 2, city: "Garça", district: "Centro" },
      { id: 3, city: "Marília", district: "Centro" },
    ];
    expect(searchAreas(areas, "aeroporto").map((a) => a.id)).toEqual([1, 0]);
    expect(searchAreas(areas, "centro garca").map((a) => a.id)).toEqual([2]);
    expect(searchAreas(areas, "MARILIA").map((a) => a.id)).toEqual([1, 3, 0]);
    expect(searchAreas(areas, "  ")).toEqual([]);
  });

  it("tempo fora do ar não conta duas vezes o que se sobrepõe, e dias antes do monitoramento ficam sem dado", () => {
    const now = Date.parse(t(23));
    const ev = mergeEvents([
      { kind: "pon_fiber_cut", since: t(10), until: t(11), places: [1] },
      { kind: "olt_unreachable", since: t(10, 30), until: t(11, 30), places: [1] },
    ]);
    expect(downMinutes(ev, Date.parse(t(0)), now, now)).toBe(90);
    const list = days(ev, t(8), now);
    expect(list).toHaveLength(30);
    expect(list[28].minutes).toBeNull();
    expect(list[29].minutes).toBe(90);
    expect(availability(ev, t(8), now)).toBeCloseTo(1 - 90 / (15 * 60));
    expect(availability(ev, t(22, 30), now)).toBeNull(); // menos de 1 h de monitoramento
  });
});
