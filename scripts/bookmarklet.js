(() => {
  const isJob = (o) => o && typeof o === "object" && [].concat(o["@type"] || []).includes("JobPosting");
  const find = (o) => {
    if (!o || typeof o !== "object") return null;
    if (Array.isArray(o)) {
      for (const x of o) { const r = find(x); if (r) return r; }
      return null;
    }
    if (isJob(o)) return o;
    return find(o["@graph"]);
  };
  let job = null;
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    try { job = find(JSON.parse(s.textContent)); } catch (e) {}
    if (job) break;
  }
  const selection = String(window.getSelection()).trim();
  if (!job) {
    if (!selection) {
      alert("Pas de données structurées sur cette page : sélectionne le texte de l'annonce puis reclique.");
      return;
    }
    const city = prompt("Ville du poste ?", "Lyon");
    if (!city) return;
    job = {
      "@type": "JobPosting",
      title: document.title,
      description: selection,
      jobLocation: { address: { addressLocality: city } },
    };
  }
  job = Object.assign({}, job);
  job["@type"] = "JobPosting";
  job.url = job.url || location.href;
  job.identifier = job.identifier || location.href;
  if (!job.description) job.description = selection || document.title;
  if (typeof job.hiringOrganization === "string") job.hiringOrganization = { name: job.hiringOrganization };
  if (Array.isArray(job.jobLocation)) job.jobLocation = job.jobLocation[0];
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(job)], { type: "application/json" }));
  a.download = "offre-" + Date.now() + ".json";
  document.body.appendChild(a);
  a.click();
  a.remove();
})();
