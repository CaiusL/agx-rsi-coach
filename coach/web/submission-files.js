(function(root) {
  "use strict";
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const bytes = n => typeof n!=="number" ? "" : n<1024 ? `${n} B` : n<1024*1024 ? `${(n/1024).toFixed(1)} KB` : `${(n/(1024*1024)).toFixed(1)} MB`;
  const validURL = url => /^\/api\/submission-files\/(fps|racing)\/[0-9a-f]{64}\/[0-9a-f]{64}\//.test(String(url || ""));
  const time = value => {
    const date=new Date(value);
    return Number.isNaN(date.getTime()) ? "" : date.toLocaleString("en-GB",{day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit",hour12:false});
  };
  function fileLink(file,download=false) {
    if (!validURL(file.url)) return `<span>${esc(file.name)}</span>`;
    return `<a href="${esc(file.url)}" ${download ? `download="${esc(file.name)}"` : 'target="_blank" rel="noopener"'}>${esc(file.name)}</a>`;
  }
  function view(games) {
    let ready=0;
    const html=["racing","fps"].map(game=>{
      const item=games?.[game]?.submission || {status:"empty"};
      const label=game==="racing" ? "Racing" : "FPS";
      const status={ready:"Ready",uploaded:"Uploaded",held:"Held",files_unavailable:"Files unavailable",empty:"No selection"}[item.status] || "Checking";
      if (item.status==="ready") ready++;
      const tag=item.status==="ready" ? "ok" : item.status==="held" || item.status==="files_unavailable" ? "warn" : "";
      const version=item.version ? `v${item.version} · ` : "";
      let schedule=item.scope==="following_round" ? "Following round draft" : item.frozen ? "Frozen round selection" : "Selected draft";
      if (item.published || item.status==="uploaded") schedule="Already uploaded to AGX";
      else if (item.matches_until_upload > 0) schedule+=` · ${item.matches_until_upload} more completed ${item.matches_until_upload === 1 ? "match" : "matches"} before automatic upload`;
      else if (item.upload_at && time(item.upload_at)) schedule+=` · upload ${time(item.upload_at)}`;
      else if (item.id && !item.automatic) schedule+=" · manual upload";
      const files=item.files || [],archive=item.archive;
      const archiveHTML=archive ? `<div class="submission-download">${fileLink(archive,true)}<span>${bytes(archive.bytes)}</span></div>` : "";
      const members=files.length ? `<details data-submission-detail="${game}-${esc(item.id)}"><summary>Inspect ${files.length} packaged files</summary>
        <ul class="submission-members">${files.map(file=>`<li>${fileLink(file,file.name.endsWith(".npz"))}<span>${bytes(file.bytes)}</span></li>`).join("")}</ul>
        <p class="submission-note">Exact package · ${esc(item.bundle_sha256?.slice(0,12))}</p></details>` : "";
      return `<article class="submission-item"><header><h3><i class="team-dot ${game}"></i>${label}</h3><span class="tag ${tag}">${status}</span></header>
        ${item.id ? `<b class="submission-name">${esc(version)}${esc(item.name)}</b><p class="submission-note">${esc(schedule)}</p>` : ""}
        ${archiveHTML}${members}${item.message ? `<p class="submission-note">${esc(item.message)}</p>` : ""}</article>`;
    }).join("");
    return {html,badge:ready ? `${ready} ready` : "No pending files"};
  }
  const api={view};
  if(typeof module!=="undefined" && module.exports)module.exports=api;
  else root.PitWallSubmissionFiles=api;
})(typeof window!=="undefined" ? window : globalThis);
