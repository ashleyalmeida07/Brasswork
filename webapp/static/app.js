// Plain JS, no framework. All text from the data is escaped before it goes into the page.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const DECISION_LABEL = { book_induction: "Book induction", more_info: "Ask for more info", decline: "Decline", undecided: "Undecided" };
let selected = null;

$("staff").value = localStorage.getItem("staff") || "";
$("staff").addEventListener("input", () => localStorage.setItem("staff", $("staff").value));
["q", "decision", "needs_review", "area"].forEach((id) => $(id).addEventListener("input", loadList));

async function loadList() {
  const params = new URLSearchParams({ q: $("q").value, decision: $("decision").value, needs_review: $("needs_review").value, area: $("area").value });
  const rows = await (await fetch("/api/applications?" + params)).json();
  $("count").textContent = rows.length + " applications";
  $("list").innerHTML = rows.map((r) => `
    <li data-id="${esc(r.application_id)}" class="${r.application_id === selected ? "active" : ""}">
      <div class="row1"><span>${esc(r.name)}</span><span>${esc(r.application_id)}</span></div>
      <div class="row2">
        ${r.requested_areas.map((a) => `<span class="badge">${esc(a)}</span>`).join("")}
        ${r.needs_review ? '<span class="badge review">needs a person</span>' : ""}
        ${r.rule_fails ? `<span class="badge fail">${r.rule_fails} rule fail</span>` : ""}
        <span class="badge ${r.decision === "undecided" ? "" : "decided"}">${DECISION_LABEL[r.decision]}</span>
      </div>
    </li>`).join("");
  document.querySelectorAll("#list li").forEach((li) => li.addEventListener("click", () => openApplication(li.dataset.id)));
}

async function openApplication(id) {
  selected = id;
  const data = await (await fetch("/api/applications/" + encodeURIComponent(id))).json();
  const a = data.application, d = data.draft, who = a.applicant;
  const field = (label, value) => `<dt>${label}</dt><dd>${esc(value) || '<span class="muted">-</span>'}</dd>`;
  const windows = a.availability.windows.map((w) => `${w.day} ${w.from}-${w.to}`).join(", ");

  $("detailPane").innerHTML = `
    <h2 style="margin-top:0">Application ${esc(a.application_id)}</h2>
    <dl>
      ${field("Name", who.name)}${field("Date of birth", who.date_of_birth)}${field("Stated age", who.stated_age)}
      ${field("Contact", [who.email, who.phone].filter(Boolean).join(" / "))}
      ${field("Channel / submitted", a.channel + " / " + a.submitted_at)}
      ${field("Requested areas", a.requested_areas.join(", "))}
      ${field("Guardian", a.guardian ? `${a.guardian.name} (${a.guardian.relationship})` : "")}
      ${field("Availability", (windows || "none") + " [" + (a.availability.timezone || "no timezone") + "] " + a.availability.notes)}
      ${field("Inductions", a.inductions.map((i) => `${i.induction} on ${i.completed_on}`).join(", "))}
      ${field("Experience", a.experience)}${field("Project idea", a.project_idea)}
    </dl>

    <h2>Rule results (checked by code)</h2>
    <table><tr><th>Area</th><th>Check</th><th>Result</th><th>Detail</th></tr>
      ${data.rule_checks.map((c) => `<tr><td>${esc(c.area_id)}</td><td>${esc(c.check)}</td>
        <td><span class="badge ${esc(c.result)}">${esc(c.result)}</span></td><td>${esc(c.detail)}</td></tr>`).join("")}
    </table>

    <h2>AI draft</h2>
    ${d ? draftHtml(d) : '<p class="muted">No draft for this application.</p>'}

    <h2>Your decision</h2>
    <div class="decision">
      <div>Current: <b>${data.decision ? DECISION_LABEL[data.decision.decision] : "none yet"}</b>
        ${data.decision && data.decision.reason ? " - " + esc(data.decision.reason) : ""}</div>
      <textarea id="reason" rows="2" placeholder="Reason (required to decline, optional otherwise)"></textarea>
      <button data-d="book_induction">Book induction</button>
      <button data-d="more_info">Ask for more information</button>
      <button data-d="decline">Decline</button>
      <span id="msg" class="error"></span>
    </div>

    <h2>History</h2>
    ${data.history.length ? `<table><tr><th>When (UTC)</th><th>Staff</th><th>Decision</th><th>Reason</th></tr>
      ${data.history.map((h) => `<tr><td>${esc(h.decided_at)}</td><td>${esc(h.staff)}</td><td>${DECISION_LABEL[h.decision]}</td><td>${esc(h.reason)}</td></tr>`).join("")}</table>`
      : '<p class="muted">No decisions recorded.</p>'}`;

  document.querySelectorAll(".decision button").forEach((b) => b.addEventListener("click", () => decide(id, b.dataset.d)));
  loadList();
}

function draftHtml(d) {
  return `<div class="draft">
    <div class="label">DRAFT written by ${esc(d.drafted_by)}${d.model ? " (" + esc(d.model) + ")" : ""}. It is not a decision.</div>
    <p>${esc(d.summary)}</p>
    <p><b>Tags:</b> ${d.tags.map((t) => `<span class="badge">${esc(t)}</span>`).join("") || "none"}</p>
    <p><b>Needs a person to read the original:</b> ${d.needs_review ? "yes" : "no"}</p>
    ${d.review_reasons.length ? `<ul>${d.review_reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : ""}
    ${d.suggested_areas.length ? `<p><b>Suggested areas:</b></p><ul>${d.suggested_areas.map((s) => `<li>${esc(s.area_id)}: ${esc(s.reason)}</li>`).join("")}</ul>` : ""}
    ${d.evidence.length ? `<p><b>Evidence:</b></p>${d.evidence.map((e) => `<blockquote>${esc(e.quote)} <span class="muted">(${esc(e.field)})</span></blockquote>`).join("")}` : ""}
    ${d.questions_for_staff.length ? `<p><b>Questions for staff:</b></p><ul>${d.questions_for_staff.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>` : ""}
  </div>`;
}

async function decide(id, decision) {
  const res = await fetch(`/api/applications/${encodeURIComponent(id)}/decision`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision, reason: $("reason").value, staff: $("staff").value }),
  });
  if (!res.ok) {
    const err = await res.json();
    $("msg").textContent = typeof err.detail === "string" ? err.detail : "Could not save";
    return;
  }
  openApplication(id);
}

loadList();
