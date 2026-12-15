// Staccato's gallery: a song list, a piano roll synced to the audio, and how each song
// was made. Plain JavaScript, no libraries. Data comes from gallery.json and each song's
// roll.json, both written by `staccato gallery`. Served by `staccato web`, the page also
// has a chat with the agent, which makes and changes songs through the local API
// (api/...); on a static host there is no API and the chat stays hidden.
"use strict";

const LANES = ["melody", "chords", "bass", "drums"]; // top to bottom
const LANE_WEIGHT = { melody: 1, chords: 1.2, bass: 0.8, drums: 0.9 };
// Canvas colours come from style.css (--roll-*, --playhead and one per lane), resolved
// through a hidden probe because light-dark() only turns into a colour once applied.
const COLOR = {};
const ROLL_VARS = [...LANES, "roll-bg", "roll-bar", "roll-lane", "roll-marker", "roll-label",
  "roll-rebuilt", "playhead", "ink"];
function readColors() {
  const probe = document.createElement("i");
  probe.hidden = true;
  document.body.append(probe);
  for (const name of ROLL_VARS) {
    probe.style.color = `var(--${name})`;
    COLOR[name] = getComputedStyle(probe).color;
  }
  probe.remove();
}
readColors();
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { readColors(); draw(); });
const RULES = {
  json: "not JSON",
  schema: "the plan's shape",
  error: "the model call",
  genre_fit: "the genre's patterns",
  request_honoured: "what was asked",
  in_key: "a chord outside the key",
  cadence: "the ending",
  melody_leap: "a melody leap",
  voice_leading: "chord voices jumping",
  melody_harmony: "a melody note clashing with its chord",
};
const GENRES = { lofi: "Lo-fi", pop: "Pop", house: "House" };

const state = {
  songs: [], byId: {}, song: null, roll: null, frame: 0, local: false, busy: false,
  chat: null, // the chat with the agent: its messages and the songs it worked on
  picked: null, // a song the person clicked in the list: the next message is about it
};
const $ = (sel, root = document) => root.querySelector(sel);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  for (const child of children.flat()) {
    if (child != null) node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

function clock(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// --- the list ---------------------------------------------------------------------

function renderList() {
  const list = $("#list");
  list.replaceChildren();
  const mine = state.songs.filter((s) => s.local);
  if (mine.length) {
    list.append(el("h3", {}, "Made here"));
    for (const s of mine) {
      list.append(s.revision
        ? card(s, `“${s.revision.text}”`, `a change to ${titleOf(s.revision.of)}`)
        : card(s, s.title, s.prompt));
    }
  }
  for (const genre of Object.keys(GENRES)) {
    const songs = state.songs.filter((s) => s.genre === genre && !s.local && !s.revision && !s.revised_as);
    if (!songs.length) continue;
    list.append(el("h3", {}, GENRES[genre]));
    for (const s of songs) list.append(card(s, s.title, s.prompt));
  }
  const revisions = state.songs.filter((s) => s.revision && !s.local);
  if (revisions.length) {
    list.append(el("h3", {}, "Revisions"));
    for (const s of revisions) {
      list.append(card(s, `“${s.revision.text}”`, `a change to ${titleOf(s.revision.of)}`));
    }
  }
}

function titleOf(id) {
  return state.byId[id] ? state.byId[id].title : id;
}

function card(song, title, line) {
  const button = el("button", { class: "card", type: "button", "data-id": song.id },
    el("b", {}, title), el("span", {}, line));
  button.addEventListener("click", () => { state.picked = song.id; location.hash = song.id; });
  return button;
}

// --- one song -------------------------------------------------------------------------

async function show(id) {
  const song = state.byId[id] || state.songs[0];
  const pair = song.revised_as ? state.byId[song.revised_as] : song; // list shows the "after"
  for (const c of document.querySelectorAll(".card")) {
    c.setAttribute("aria-current", String(c.dataset.id === pair.id || c.dataset.id === song.id));
  }
  const player = $("#player");
  const audio = $("audio", player);
  if (audio) audio.pause();
  player.replaceChildren($("#player-template").content.cloneNode(true));
  state.song = song;
  state.roll = await (await fetch(song.files.roll)).json();
  if (state.song !== song) return; // another song was picked while this one loaded

  $(".facts", player).replaceChildren(
    el("span", { class: "chip" }, GENRES[song.genre]),
    `${song.key} · ${song.bpm} BPM · ${song.bars} bars · ${song.length}`,
  );
  $(".title", player).textContent = song.title;
  $(".prompt", player).textContent = song.revision ? song.revision.text : song.prompt;
  renderVersions(song);
  renderLegend();
  renderMade(song);
  renderMusic(song);
  $(".downloads", player).replaceChildren(
    el("a", { href: song.files.midi, download: `${song.id}.mid` }, "Download .mid"),
    el("a", { href: song.files.plan }, "Song plan (JSON)"),
    el("a", { href: song.files.audio, download: `${song.id}.${song.files.audio.split(".").pop()}` }, "Audio"),
  );
  wireTransport(song);
  draw();
}

function renderVersions(song) {
  const box = $(".versions");
  const before = song.revision ? state.byId[song.revision.of] : song.revised_as ? song : null;
  if (!before) return;
  const after = song.revision ? song : state.byId[before.revised_as];
  for (const [label, target] of [["Before", before], ["After", after]]) {
    const b = el("button", { type: "button", "aria-pressed": String(target === song) }, label);
    b.addEventListener("click", () => { if (target !== song) show(target.id); });
    box.append(b);
  }
}

function renderLegend() {
  const legend = $(".legend");
  for (const t of state.roll.tracks) {
    legend.append(el("li", {}, el("i", { style: `background:var(--${t.name})` }),
      `${t.name} · ${t.instrument.replaceAll("_", " ")}`));
  }
  if (state.song.revision) {
    const n = state.song.revision.rebuilt.length;
    legend.append(n
      ? el("li", {}, el("i", { class: "rebuilt" }), `rebuilt by this change (${n} clip${n > 1 ? "s" : ""})`)
      : el("li", {}, "this change rebuilt no clips: every note is where it was"));
  }
}

function ruleList(rules) {
  return rules.map((r) => RULES[r] || r.replaceAll("_", " ")).join(", ");
}

function renderMade(song) {
  const steps = $(".steps");
  const m = song.made;
  if (song.revision) {
    const r = song.revision;
    steps.append(el("li", {}, `Asked to change “${r.text}”. The model aimed at `,
      el("code", {}, r.target),
      el("span", { class: "sub" }, `changed: ${r.changed.join(", ") || "nothing"}`)));
    if (r.message) steps.append(el("li", {}, `The model's note: ${r.message}`));
  } else if (m.by === "hand") {
    steps.append(el("li", {}, "Written by hand, as an example plan. The change below was made by the model."));
  } else {
    steps.append(el("li", {}, `Asked: “${song.prompt}”`));
  }
  if (m.by !== "hand") {
    m.tries.forEach((t, i) => {
      if (!t.broke.length && !t.notes.length) {
        steps.append(el("li", { class: "ok" }, `Try ${i + 1} passed every check.`));
        return;
      }
      const what = t.broke.length ? `broke ${ruleList(t.broke)}` : "had a problem";
      steps.append(el("li", { class: "retry" }, `Try ${i + 1} ${what}; it went back to the model.`,
        t.notes.map((n) => el("span", { class: "sub" }, n))));
    });
    if (m.code_fixes.length) {
      steps.append(el("li", {}, "Code fixed the bookkeeping:",
        m.code_fixes.map((f) => el("span", { class: "sub" }, f))));
    }
    if (m.repaired) steps.append(el("li", {}, "The verifiers' automatic fixes were applied."));
    const onLaptop = m.by.startsWith("ollama/") ? " on a laptop" : "";
    const model = m.by.replace(/^ollama\//, "");
    const cost = m.cost ? `$${m.cost.toFixed(4)}` : "$0";
    steps.append(el("li", {}, `${model}${onLaptop}: ${m.seconds} s, ${m.tokens.toLocaleString()} tokens, ${cost}.`));
  }
  for (const p of song.on_purpose) {
    steps.append(el("li", { class: "purpose" }, `On purpose: ${RULES[p.rule] || p.rule} (${p.where})`,
      el("span", { class: "sub" }, p.why)));
  }
}

function renderMusic(song) {
  const box = $(".sections");
  for (const s of song.sections) {
    const chords = s.chords.map((c) => el("span", { title: `${c.beats} beats` }, `${c.rn} `, el("small", {}, c.notes)));
    box.append(el("div", { class: "section" }, el("b", {}, s.name),
      el("span", { class: "bars" }, `${s.bars} bars${s.mute.length ? `, no ${s.mute.join(" or ")}` : ""}`),
      el("div", { class: "chords" }, chords)));
  }
  // The order it plays in, with how each part is arranged: "intro (sparse) → toms fill → verse".
  const steps = song.arrangement
    ? song.arrangement.flatMap((a) => {
      const how = [a.level !== "normal" ? a.level : null, a.crash ? "crash" : null].filter(Boolean);
      const name = how.length ? `${a.section} (${how.join(", ")})` : a.section;
      return a.fill === "none" ? [name] : [name, a.fill === "build" ? "build" : `${a.fill} fill`];
    })
    : song.form;
  $(".form").textContent = `Plays as: ${steps.join(" → ")}`;
}

// --- the chat with the agent (only with `staccato web`) ---------------------------------

const GREETING = "Hi! Describe the song in your head: a genre, a mood, what it's for. I'll make " +
  "it, then you can change anything, in your own words. No production knowledge needed.";
const STARTERS = [
  "a rainy lo-fi beat to study to",
  "an upbeat pop song with a catchy melody",
  "a deep house track for a late-night drive",
];

async function openChat() {
  const saved = localStorage.getItem("staccato-chat");
  if (saved) {
    const response = await fetch(`api/chats/${saved}`);
    if (response.ok) return response.json();
  }
  const chat = await (await fetch("api/chats", { method: "POST" })).json();
  localStorage.setItem("staccato-chat", chat.id);
  return chat;
}

function renderChat() {
  const log = $(".chat-log");
  log.replaceChildren();
  bubble("assistant", GREETING);
  for (const m of state.chat.messages) bubble(m.role, m.text, m.song);
  const last = state.chat.messages.at(-1);
  options(state.chat.messages.length ? (last && last.role === "assistant" ? last.options : []) : STARTERS);
}

function bubble(role, text, songId) {
  const item = el("li", { class: role }, el("p", {}, text));
  if (songId) {
    const play = el("button", { type: "button", class: "to-song" }, `Show “${titleOf(songId)}”`);
    play.addEventListener("click", () => { location.hash = songId; });
    item.append(play);
  }
  $(".chat-log").append(item);
  item.scrollIntoView({ block: "nearest", behavior: "smooth" });
  return item;
}

function options(list) {
  const box = $(".chat-options");
  box.replaceChildren();
  for (const text of list || []) {
    const b = el("button", { type: "button" }, text);
    b.addEventListener("click", () => send(text));
    box.append(b);
  }
}

async function send(text) {
  if (state.busy || !text) return;
  const song = state.picked && state.picked !== state.chat.songs.at(-1) ? state.picked : null;
  state.picked = null;
  options([]);
  bubble("user", text);
  const work = bubble("work", "Thinking…");
  const steps = el("ol", { class: "steps-log" });
  work.append(steps);
  const note = (line, cls) => steps.append(el("li", cls ? { class: cls } : {}, line));
  setBusy(true);
  let response;
  let body;
  try {
    response = await fetch(`api/chats/${state.chat.id}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(song ? { text, song } : { text }),
    });
    body = await response.json();
  } catch (error) {
    finish(work, "Could not reach the Staccato server. Is staccato web still running?", true);
    return;
  }
  if (!response.ok) {
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail;
    finish(work, detail, true);
    return;
  }
  const events = new EventSource(`api/jobs/${body.job}`);
  events.onmessage = async (message) => {
    const event = JSON.parse(message.data);
    if (event.say) note(event.say);
    if (event.failed) {
      events.close();
      finish(work, `Something went wrong: ${event.failed}`, true);
    }
    if (event.done) {
      events.close();
      const { message: reply, song: made } = event.done;
      if (made) {
        addSongs([made]);
        renderList();
      }
      state.chat = await (await fetch(`api/chats/${state.chat.id}`)).json();
      finish(work, null);
      bubble("assistant", reply.text, reply.song);
      options(reply.options);
      if (made) location.hash = made.id;
    }
  };
  events.onerror = () => {
    events.close();
    finish(work, "Lost the connection to the Staccato server.", true);
  };
}

// The progress lines fold away once the reply is in; a failure stays in view.
function finish(work, text, failed = false) {
  const lines = $(".steps-log", work);
  $("p", work).textContent = text || `How I did it (${lines.children.length} steps)`;
  if (failed) work.classList.add("bad");
  else if (lines.children.length) {
    const details = el("details", {}, el("summary", {}, $("p", work).textContent), lines);
    work.replaceChildren(details);
  } else work.remove();
  setBusy(false);
}

function setBusy(busy) {
  state.busy = busy;
  for (const b of document.querySelectorAll(".ask button, .chat-options button")) b.disabled = busy;
}

function addSongs(songs) {
  for (const s of songs) {
    if (!state.byId[s.id]) state.songs.unshift(s);
    state.byId[s.id] = s;
  }
}

async function startLocal() {
  let health;
  try {
    const response = await fetch("api/health");
    if (!response.ok) return;
    health = await response.json();
  } catch {
    return; // a static host: no API
  }
  state.local = true;
  const mine = await (await fetch("api/songs")).json();
  addSongs(mine.songs.slice().reverse()); // the server sends newest first; keep that order
  const studio = $("#studio");
  studio.hidden = false;
  $(".chat-model", studio).textContent = `· ${health.model.replace(/^ollama\//, "")}`;
  $(".chat-form", studio).addEventListener("submit", (event) => {
    event.preventDefault();
    const input = $("#chat-text");
    const text = input.value.trim();
    input.value = "";
    send(text);
  });
  $(".new-chat", studio).addEventListener("click", async () => {
    if (state.busy) return;
    localStorage.removeItem("staccato-chat");
    state.chat = await openChat();
    renderChat();
  });
  state.chat = await openChat();
  renderChat();
}

// --- playback ----------------------------------------------------------------------

function wireTransport(song) {
  const audio = $("audio");
  const button = $(".play");
  audio.src = song.files.audio;
  button.addEventListener("click", () => (audio.paused ? audio.play() : audio.pause()));
  audio.addEventListener("play", () => { button.setAttribute("aria-pressed", "true"); button.setAttribute("aria-label", "Pause"); tick(); });
  audio.addEventListener("pause", () => { button.setAttribute("aria-pressed", "false"); button.setAttribute("aria-label", "Play"); });
  audio.addEventListener("ended", () => drawPlayhead());
  $(".roll-wrap").addEventListener("click", (event) => {
    const box = event.currentTarget.getBoundingClientRect();
    const beat = ((event.clientX - box.left) / box.width) * state.roll.length;
    audio.currentTime = (beat * 60) / state.roll.bpm;
    drawPlayhead();
  });
}

function tick() {
  cancelAnimationFrame(state.frame);
  drawPlayhead();
  const audio = $("audio");
  if (audio && !audio.paused) state.frame = requestAnimationFrame(tick);
}

// --- the piano roll ----------------------------------------------------------------

function sized(canvas) {
  const ratio = window.devicePixelRatio || 1;
  const { width, height } = canvas.getBoundingClientRect();
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  return [ctx, width, height];
}

function lanes(height) {
  const top = 20;
  const tracks = LANES.map((name) => state.roll.tracks.find((t) => t.name === name)).filter(Boolean);
  const total = tracks.reduce((sum, t) => sum + LANE_WEIGHT[t.name], 0);
  let y = top;
  return tracks.map((t) => {
    const h = ((height - top) * LANE_WEIGHT[t.name]) / total;
    const pitches = t.drums ? [...new Set(t.notes.map((n) => n[2]))].sort((a, b) => a - b) : null;
    const lo = Math.min(...t.notes.map((n) => n[2])) - 1;
    const hi = Math.max(...t.notes.map((n) => n[2])) + 1;
    const lane = { track: t, y, h, pitches, lo, hi };
    y += h;
    return lane;
  });
}

function draw() {
  if (!state.roll) return;
  const [ctx, width, height] = sized($(".roll"));
  const { length, markers } = state.roll;
  const x = (beat) => (beat / length) * width;
  const laneList = lanes(height);

  ctx.fillStyle = COLOR["roll-bg"];
  ctx.fillRect(0, 0, width, height);
  ctx.strokeStyle = COLOR["roll-bar"];
  for (let bar = 0; bar <= length; bar += 4) {
    ctx.beginPath(); ctx.moveTo(x(bar) + 0.5, 20); ctx.lineTo(x(bar) + 0.5, height); ctx.stroke();
  }
  for (const lane of laneList) {
    ctx.strokeStyle = COLOR["roll-lane"];
    ctx.beginPath(); ctx.moveTo(0, lane.y + 0.5); ctx.lineTo(width, lane.y + 0.5); ctx.stroke();
  }

  // Clips a revision rebuilt: a soft band behind their notes.
  const rebuilt = new Set(state.song.revision ? state.song.revision.rebuilt : []);
  for (const lane of laneList) {
    for (const clip of lane.track.clips) {
      if (!rebuilt.has(`${lane.track.name}/${clip.name}`)) continue;
      ctx.fillStyle = COLOR["roll-rebuilt"];
      ctx.fillRect(x(clip.start), lane.y + 1, x(clip.length), lane.h - 2);
      ctx.strokeStyle = COLOR.ink;
      ctx.strokeRect(x(clip.start) + 0.5, lane.y + 1.5, x(clip.length) - 1, lane.h - 3);
    }
  }

  for (const lane of laneList) {
    const rows = lane.pitches ? lane.pitches.length + 1 : lane.hi - lane.lo;
    const rowH = (lane.h - 6) / rows;
    const y = (pitch) => lane.pitches
      ? lane.y + 3 + (rows - 1 - lane.pitches.indexOf(pitch)) * rowH
      : lane.y + 3 + (lane.hi - pitch - 1) * rowH;
    ctx.fillStyle = COLOR[lane.track.name];
    for (const [start, len, pitch, vel] of lane.track.notes) {
      ctx.globalAlpha = 0.35 + (0.65 * vel) / 127;
      ctx.fillRect(x(start), y(pitch), Math.max(1.5, x(len) - 0.5), Math.max(1.5, rowH - 0.5));
    }
    ctx.globalAlpha = 1;
  }

  // Section markers, labelled along the top.
  ctx.font = "11px ui-monospace, SFMono-Regular, Menlo, monospace";
  ctx.textBaseline = "middle";
  markers.forEach((m, i) => {
    const left = x(m.start);
    const right = i + 1 < markers.length ? x(markers[i + 1].start) : width;
    ctx.strokeStyle = COLOR["roll-marker"];
    ctx.beginPath(); ctx.moveTo(left + 0.5, 0); ctx.lineTo(left + 0.5, height); ctx.stroke();
    ctx.fillStyle = COLOR["roll-label"];
    ctx.save();
    ctx.beginPath(); ctx.rect(left, 0, right - left - 4, 20); ctx.clip();
    ctx.fillText(m.name, left + 5, 10);
    ctx.restore();
  });
  drawPlayhead();
}

function drawPlayhead() {
  const canvas = $(".overlay");
  const audio = $("audio");
  if (!canvas || !audio || !state.roll) return;
  const [ctx, width, height] = sized(canvas);
  const seconds = audio.currentTime || 0;
  const beat = (seconds * state.roll.bpm) / 60;
  const songSeconds = (state.roll.length * 60) / state.roll.bpm;
  $(".time").textContent = `${clock(seconds)} / ${clock(songSeconds)}`;
  if (beat <= 0 || beat > state.roll.length) return;
  const x = (beat / state.roll.length) * width;
  ctx.fillStyle = COLOR.playhead;
  ctx.fillRect(x - 1, 0, 2, height);
}

// --- start ---------------------------------------------------------------------------

document.addEventListener("keydown", (event) => {
  if (event.code !== "Space" || event.target.closest("button, a, input, textarea")) return;
  const audio = $("audio");
  if (!audio) return;
  event.preventDefault();
  audio.paused ? audio.play() : audio.pause();
});
new ResizeObserver(() => draw()).observe(document.body);
window.addEventListener("hashchange", () => show(location.hash.slice(1)));

(async function start() {
  try {
    const data = await (await fetch("gallery.json")).json();
    if (data.listen) $(".listen-link").hidden = false;
    state.songs = data.songs;
    for (const s of state.songs) state.byId[s.id] = s;
    await startLocal();
    if (!state.songs.length) {
      $("#player").replaceChildren(el("p", { class: "loading" }, "No songs yet: describe one above."));
      return;
    }
    renderList();
    await show(location.hash.slice(1));
  } catch (error) {
    $("#player").replaceChildren(el("p", { class: "loading" },
      "Could not load the songs. Serve this folder over HTTP (uv run staccato gallery --serve)."));
    console.error(error);
  }
})();
