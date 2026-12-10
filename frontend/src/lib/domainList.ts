const DOMINIO = /^\.?[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$/;

export function normalizarDominio(valor: string): string | null {
  const dominio = valor.trim().toLowerCase().replace(/\.+$/, "").replace(/^\*\./, ".");
  return DOMINIO.test(dominio) ? dominio : null;
}

export function errorDeDominio(dominio: string, lista: string[], reservados: string[] = []): string | null {
  const otraForma = dominio.startsWith(".") ? dominio.slice(1) : `.${dominio}`;
  if (lista.includes(dominio)) return "v2.domainExists";
  if ([...lista, ...reservados].includes(otraForma)) return "v2.domainDotConflict";
  return null;
}
