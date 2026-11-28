import net from "node:net";

const listenHost = process.env.ATV_HOST || "0.0.0.0";
const listenPort = Number(process.env.ATV_PORT || 8765);
const targetHost = process.env.ATV_INTERNAL_HOST || "127.0.0.1";
const targetPort = Number(process.env.ATV_INTERNAL_PORT || 8766);

const server = net.createServer((clientSocket) => {
  const upstream = net.connect(targetPort, targetHost);

  clientSocket.setNoDelay(true);
  upstream.setNoDelay(true);

  clientSocket.pipe(upstream);
  upstream.pipe(clientSocket);

  const cleanup = () => {
    if (!clientSocket.destroyed) clientSocket.destroy();
    if (!upstream.destroyed) upstream.destroy();
  };

  clientSocket.on("error", cleanup);
  upstream.on("error", cleanup);
  clientSocket.on("close", () => {
    if (!upstream.destroyed) upstream.end();
  });
  upstream.on("close", () => {
    if (!clientSocket.destroyed) clientSocket.end();
  });
});

server.on("error", (err) => {
  console.error(`LAN proxy error on ${listenHost}:${listenPort}:`, err.message);
  process.exit(1);
});

server.listen(listenPort, listenHost, () => {
  console.log(
    `LAN proxy listening on ${listenHost}:${listenPort} -> ${targetHost}:${targetPort}`
  );
});

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => {
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 1000).unref();
  });
}
