"use strict";
/* Fractal API demo: in-browser simulation mirroring the Python rules
   (depth budget, node budget, truncation, (path, depth) cache) on
   embedded deterministic toy data. No network requests are made. */

// ---------- Embedded toy tree: galaxy > system > planet > continent > country > city ----------
function slug(name) { return name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""); }
let seed = 42;
function nextValue() { seed = (seed * 1103515245 + 12345) % 2147483648; return Math.round((seed / 2147483648) * 1000) / 10; }

const LEVELS = [
  { kind: "system", names: ["Sol", "Kepler-186", "TRAPPIST-1"] },
  { kind: "planet", names: ["Earth", "Mars", "Venus", "Kepler-186f", "Kepler-186e", "TRAPPIST-1e", "TRAPPIST-1f", "TRAPPIST-1g"] },
  { kind: "continent", names: ["Europe", "Asia", "Africa", "Oceania", "Northreach", "Southreach"] },
  { kind: "country", names: ["Alderland", "Brennia", "Corval", "Dunmore", "Estria", "Falken"] },
  { kind: "city", names: ["Port Alder", "New Bren", "Corval City", "Dunmore Town", "Estria Port", "Falkenberg", "Lowmarket", "Highfield"] },
];

function buildNode(id, name, kind, path, depth, nameOffset) {
  const node = { id, name, kind, path, depth, value: nextValue(),
                 attrs: { toy: true }, children: [] };
  if (depth < LEVELS.length) {
    const level = LEVELS[depth];
    const branching = 2 + ((nameOffset + depth) % 2); // deterministic 2-3 children
    for (let i = 0; i < branching; i++) {
      const childName = level.names[(nameOffset * 2 + i + depth) % level.names.length];
      const childId = slug(childName);
      if (node.children.some((c) => c.id === childId)) continue;
      const childPath = path ? path + "/" + childId : childId;
      node.children.push(buildNode(childId, childName, level.kind, childPath, depth + 1, nameOffset + i + 1));
    }
  }
  return node;
}
const ROOT = buildNode("milky-way", "Milky Way", "galaxy", "", 0, 0);

function resolve(path) {
  if (!path) return ROOT;
  let node = ROOT;
  for (const segment of path.split("/")) {
    const next = node.children.find((c) => c.id === segment);
    if (!next) throw new Error("unknown segment: " + segment);
    node = next;
  }
  return node;
}
function parentPath(path) {
  if (!path) return null;
  const idx = path.lastIndexOf("/");
  return idx === -1 ? "" : path.slice(0, idx);
}

// ---------- Representation: same shape at every level, budgets + truncation ----------
function summary(node) {
  return { id: node.id, name: node.name, kind: node.kind, path: node.path,
           depth: node.depth, value: node.value, attrs: node.attrs,
           child_count: node.children.length };
}
function represent(path, depthBudget, nodeBudget) {
  const start = resolve(path);
  // Breadth-first expansion so a node budget truncates the deepest frontier first.
  const rootRep = Object.assign(summary(start), { children: [], truncated: false });
  let used = 1;
  let frontier = [{ node: start, rep: rootRep }];
  for (let level = 0; level < depthBudget; level++) {
    const nextFrontier = [];
    for (const { node, rep } of frontier) {
      for (const child of node.children) {
        if (nodeBudget !== null && used >= nodeBudget) break;
        const childRep = Object.assign(summary(child), { children: [], truncated: false });
        rep.children.push(childRep);
        used += 1;
        nextFrontier.push({ node: child, rep: childRep });
      }
    }
    frontier = nextFrontier;
    if (!frontier.length) break;
  }
  (function markTruncated(rep) {
    rep.truncated = rep.child_count > rep.children.length;
    rep.children.forEach(markTruncated);
  })(rootRep);
  rootRep.budget = { depth_remaining: depthBudget, nodes_used: used, node_budget: nodeBudget };
  rootRep.links = { self: "/api/" + path + "?depth=" + depthBudget,
                    zoom_out: parentPath(path) === null ? null : "/api/" + parentPath(path) + "?depth=" + depthBudget };
  return rootRep;
}
function flatRepresent(node) {
  return Object.assign(summary(node), { children: node.children.map(summary) });
}
function subtreeNodes(node, out) {
  out = out || []; out.push(node);
  node.children.forEach((c) => subtreeNodes(c, out));
  return out;
}

// ---------- Simulated (path, depth, node_budget) cache ----------
const cache = new Map();
let cacheHits = 0, cacheMisses = 0;
function cachedRepresent(path, depthBudget, nodeBudget) {
  const key = path + "|" + depthBudget + "|" + (nodeBudget === null ? "none" : nodeBudget);
  if (cache.has(key)) { cacheHits += 1; return { rep: cache.get(key), hit: true }; }
  cacheMisses += 1;
  const rep = represent(path, depthBudget, nodeBudget);
  cache.set(key, rep);
  return { rep, hit: false };
}

// ---------- UI ----------
const state = { path: "", depth: 2, nodeBudget: null };
const $ = (id) => document.getElementById(id);

function renderNode(rep, isRoot) {
  const card = document.createElement("article");
  card.className = "node";
  const head = document.createElement("div");
  head.className = "node-head";
  const name = document.createElement("span"); name.className = "node-name"; name.textContent = rep.name;
  const kind = document.createElement("span"); kind.className = "kind"; kind.textContent = rep.kind;
  const meta = document.createElement("span"); meta.className = "meta";
  meta.textContent = "path: " + (rep.path || "(root)") + " · value: " + rep.value +
                     " · children: " + rep.child_count;
  head.append(name, kind, meta);
  if (!isRoot) {
    const zoom = document.createElement("button");
    zoom.type = "button";
    zoom.textContent = "Zoom in to " + rep.name;
    zoom.setAttribute("aria-label", "Zoom in to " + rep.name + " (" + rep.path + ")");
    zoom.addEventListener("click", () => { state.path = rep.path; render(); });
    head.appendChild(zoom);
  }
  if (rep.truncated) {
    const badge = document.createElement("span");
    badge.className = "truncated";
    const hidden = rep.child_count - rep.children.length;
    badge.textContent = "Truncated: " + hidden + " of " + rep.child_count +
      " children not shown (budget reached) — zoom in or raise the budget";
    head.appendChild(badge);
  }
  card.appendChild(head);
  if (rep.children.length) {
    const kids = document.createElement("div");
    kids.className = "children";
    rep.children.forEach((child) => kids.appendChild(renderNode(child, false)));
    card.appendChild(kids);
  }
  return card;
}

function renderBreadcrumb() {
  const nav = $("breadcrumb");
  nav.textContent = "";
  const segments = state.path ? state.path.split("/") : [];
  const crumbs = [{ label: "Milky Way (root)", path: "" }];
  segments.forEach((seg, i) => crumbs.push({ label: seg, path: segments.slice(0, i + 1).join("/") }));
  crumbs.forEach((crumb, i) => {
    if (i > 0) { const sep = document.createElement("span"); sep.className = "sep"; sep.textContent = "›"; nav.appendChild(sep); }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = crumb.label;
    if (crumb.path === state.path) btn.setAttribute("aria-current", "page");
    btn.addEventListener("click", () => { state.path = crumb.path; render(); });
    nav.appendChild(btn);
  });
}

function render() {
  const { rep, hit } = cachedRepresent(state.path, state.depth, state.nodeBudget);

  $("zoom-out").disabled = state.path === "";
  renderBreadcrumb();
  $("depth-value").textContent = state.depth + (state.depth === 1 ? " level" : " levels");

  const tree = $("tree");
  tree.textContent = "";
  tree.appendChild(renderNode(rep, true));

  // Counters: fractal (this one response) vs flat (one request per subtree node).
  const fractalBytes = JSON.stringify(rep).length;
  const nodes = subtreeNodes(resolve(state.path));
  const flatBytes = nodes.reduce((sum, n) => sum + JSON.stringify(flatRepresent(n)).length, 0);
  $("fractal-requests").textContent = "1";
  $("fractal-bytes").textContent = String(fractalBytes);
  $("flat-requests").textContent = String(nodes.length);
  $("flat-bytes").textContent = String(flatBytes);
  $("counter-note").textContent = "Current subtree holds " + nodes.length + " toy nodes. " +
    "The fractal response above used " + rep.budget.nodes_used + " of them within the budget" +
    (rep.truncated || JSON.stringify(rep).includes('"truncated":true')
      ? "; some nodes are truncated, so exploring everything still needs further zooms."
      : "; nothing in this response is truncated.");

  $("cache-status").textContent = hit ? "cache hit" : "cache miss";
  $("cache-hits").textContent = String(cacheHits);
  $("cache-misses").textContent = String(cacheMisses);
  $("cache-size").textContent = String(cache.size);

  $("status").textContent = "Showing " + (state.path || "root (Milky Way)") +
    " at depth budget " + state.depth +
    ", node budget " + (state.nodeBudget === null ? "unlimited" : state.nodeBudget) +
    ": " + rep.budget.nodes_used + " nodes in this response, cache " + (hit ? "hit" : "miss") + ".";
}

function init() {
  $("zoom-out").addEventListener("click", () => {
    const parent = parentPath(state.path);
    if (parent !== null) { state.path = parent; render(); }
  });
  $("depth-budget").addEventListener("input", (e) => { state.depth = Number(e.target.value); render(); });
  $("node-budget").addEventListener("input", (e) => {
    const v = e.target.value.trim();
    state.nodeBudget = v === "" ? null : Math.max(1, Math.floor(Number(v)) || 1);
    render();
  });
  $("clear-cache").addEventListener("click", () => {
    cache.clear(); cacheHits = 0; cacheMisses = 0; render();
  });
  render();
  $("loading").hidden = true;
  $("app").hidden = false;
}

document.addEventListener("DOMContentLoaded", () => { setTimeout(init, 30); });
