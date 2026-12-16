import { describe, expect, it } from "vitest";
import { GROUP_PX, hitTest, layout, worldXY, type MapPoint, type View } from "../components/pointsLayer";

const pt = (id: string, lat: number, lon: number, over: Partial<MapPoint<string>> = {}): MapPoint<string> => {
  const [wx, wy] = worldXY(lat, lon);
  return { kind: "customer", lat, lon, wx, wy, color: "#000", size: 5, order: 0, groupable: true, ref: id, ...over };
};

// a tela começa no primeiro ponto, com zoom 14
const zoom = 14;
const at = (lat: number, lon: number) => {
  const [x, y] = worldXY(lat, lon);
  return [x * 2 ** zoom, y * 2 ** zoom];
};
const [ox, oy] = at(-22.2, -49.95);
const view: View = { zoom, ox: ox - 100, oy: oy - 100, width: 800, height: 600 };

describe("camada de pontos do mapa", () => {
  const near = [pt("a", -22.2, -49.95), pt("b", -22.2001, -49.9501), pt("c", -22.2002, -49.9499)];
  const alone = pt("d", -22.205, -49.94);
  const bad = pt("e", -22.2001, -49.95, { groupable: false, order: 4 });
  const cto = pt("t", -22.2, -49.95, { kind: "cto", size: 8, order: 10, groupable: false });
  const far = pt("f", -23.5, -46.6); // São Paulo: fora da tela

  it("desenha só o que está na tela e agrupa os sem problema", () => {
    const { placed, groups } = layout([...near, alone, bad, cto, far], view, true);
    expect(groups).toHaveLength(1);
    expect(groups[0].n).toBe(3);
    expect(groups[0].bounds).toEqual([[-22.2002, -49.9501], [-22.2, -49.9499]]);
    // o sozinho na célula fica como ponto; os com problema e a CTO nunca agrupam; por ordem de desenho
    expect(placed.map((p) => p.p.ref)).toEqual(["d", "e", "t"]);
    expect(placed.find((p) => p.p.ref === "t")!.s).toBe(8 * 0.75); // CTO menor de longe
  });

  it("sem agrupar, todos viram pontos", () => {
    const { placed, groups } = layout([...near, far], view, false);
    expect(groups).toEqual([]);
    expect(placed).toHaveLength(3);
  });

  it("o clique acha o de cima, depois o grupo", () => {
    const { placed, groups } = layout([...near, bad, cto], view, true);
    const t = placed.find((p) => p.p.ref === "t")!;
    expect(hitTest(placed, groups, t.x + 2, t.y)).toEqual({ point: cto });
    const g = groups[0];
    expect(hitTest([], groups, g.x + 5, g.y)).toEqual({ group: g });
    expect(hitTest(placed, groups, g.x + GROUP_PX * 3, g.y)).toBeNull();
  });
});
