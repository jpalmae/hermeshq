export function pestañaPedida(search: string, validas: readonly string[]): string | null {
  const pedida = new URLSearchParams(search).get("tab");
  return pedida && validas.includes(pedida) ? pedida : null;
}
