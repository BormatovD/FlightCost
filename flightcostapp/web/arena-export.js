// Match the existing request size limit at Caddy and FlightCost.
const POST_LIMIT = 1_000_000;

export async function downloadArenaXlsx(section, sheets, probe) {
  const headers = { 'Content-Type': 'application/json' };
  let body = new Blob([JSON.stringify({ section, sheets })]);
  if (body.size > POST_LIMIT) {
    let compressor;
    try {
      compressor = new CompressionStream('gzip');
    } catch (cause) {
      const error = new Error('This browser cannot compress large workbook requests', { cause });
      error.code = 'compression_unavailable';
      throw error;
    }
    body = await new Response(body.stream().pipeThrough(compressor)).blob();
    headers['Content-Encoding'] = 'gzip';
  }

  const response = await fetch('/api/arena.xlsx' + (probe ? '?probe=dev' : ''), {
    method: 'POST',
    headers,
    body,
  });
  if (!response.ok) throw new Error(`Arena workbook request failed (${response.status})`);

  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = `flightcost-arena-${section}.xlsx`;
  document.body.append(link);
  link.click();
  link.remove();
  // Give the browser time to read the object URL after the click.
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
