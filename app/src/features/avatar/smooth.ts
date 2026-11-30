// アバターの動きの部品が共通で使う「滑らかに近づける」計算。

/** current を target へ滑らかに近づける。dt に依存させてフレームレートが変わっても速さを揃える */
export function approach(current: number, target: number, speed: number, dt: number): number {
  return current + (target - current) * (1 - Math.exp(-speed * dt));
}
