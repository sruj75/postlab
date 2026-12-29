// The page behind a link. Everything about whose link it is comes after the `#`, which browsers
// don't send, and nothing here sends it either: the page may load and contact nothing at all.

const DOWNLOAD = "https://github.com/sruj75/postlab/releases/latest";

const script = `
const link = location.hash.slice(1);
const parts = link.split(".");
let name = "";
try {
  const bytes = Uint8Array.from(atob(parts[3].replaceAll("-", "+").replaceAll("_", "/")), (c) => c.charCodeAt(0));
  name = new TextDecoder("utf-8", { fatal: true }).decode(bytes).slice(0, 40);
} catch {}
const mac = parts[0] === "mac1"; // for another Mac of the same person
const good = parts.length === 4 && (mac || parts[0] === "1") && /^[\\w-]{43}$/.test(parts[1]) && /^[\\w-]{43}$/.test(parts[2]) && name;
if (good) {
  document.getElementById("title").textContent = mac ? "Make this one of " + name + "'s Macs?" : "Connect with " + name + "?";
  document.getElementById(mac ? "mac" : "person").hidden = false;
  document.getElementById("open").href = "postlab://connect#" + link;
}
document.getElementById(good ? "good" : "bad").hidden = false;
`;

const style = `
:root { color-scheme: dark; }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #000; color: #f5f5f7; font: 16px/1.5 system-ui, sans-serif; }
main { max-width: 26rem; padding: 2rem; overflow-wrap: anywhere; }
h1 { font-size: 1.6rem; line-height: 1.2; margin: 0 0 1rem; }
p { color: #d2d2d7; margin: 0 0 1.5rem; }
a { color: #ffd84d; }
a.open { display: inline-block; background: #ffd84d; color: #000; padding: .6rem 1.2rem; border-radius: 6px; font-weight: 600; text-decoration: none; }
a:focus-visible { outline: 2px solid #f5f5f7; outline-offset: 3px; }
`;

const html = `<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>PostLab</title>
<style>${style}</style>
<main>
  <div id="good" hidden>
    <h1 id="title"></h1>
    <p id="person" hidden>Connected people can use each other's Macs for training while they're idle. They get your request, and nothing happens until they accept.</p>
    <p id="mac" hidden>Only if you are that person. Open this on the Mac you want to add, within 10 minutes. Your main Mac then asks you to compare a number.</p>
    <p><a class="open" id="open" href="#">Open in PostLab</a></p>
    <p>No PostLab yet? <a href="${DOWNLOAD}" rel="noreferrer">Download it for Mac</a>, then open this link again.</p>
  </div>
  <div id="bad" hidden>
    <h1>This link is damaged</h1>
    <p>Copy the whole link again, or ask for a new one.</p>
  </div>
  <noscript><p>Copy this page's whole address and paste it in PostLab, under Connections.</p></noscript>
</main>
<script>${script}</script>
</html>
`;

const sha256 = async (text: string) => {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return `'sha256-${btoa(String.fromCharCode(...new Uint8Array(hash)))}'`;
};

export async function page(): Promise<Response> {
  const policy = `default-src 'none'; script-src ${await sha256(script)}; style-src ${await sha256(style)}; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`;
  return new Response(html, {
    headers: {
      "content-type": "text/html; charset=utf-8",
      "content-security-policy": policy,
      "referrer-policy": "no-referrer",
      "x-content-type-options": "nosniff",
      "cache-control": "public, max-age=300",
    },
  });
}
