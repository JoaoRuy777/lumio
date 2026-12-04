// simpleheat não traz tipos: só o que a camada de calor usa.
declare module "simpleheat" {
  interface SimpleHeat {
    data(points: [number, number, number][]): SimpleHeat;
    max(max: number): SimpleHeat;
    radius(r: number, blur?: number): SimpleHeat;
    gradient(grad: Record<number, string>): SimpleHeat;
    resize(): void;
    draw(minOpacity?: number): SimpleHeat;
  }
  export default function simpleheat(canvas: HTMLCanvasElement): SimpleHeat;
}
