(function () {
    function trackVisit(qid) {
        if (!document.body.dataset.trackVisits || !qid) return;
        var payload = { qid: qid };
        if (document.body.dataset.campaignId) {
            payload.campaign_id = document.body.dataset.campaignId;
        }
        fetch("/api/tasks/visits", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
            keepalive: true
        }).catch(function () {
            // Tracking is best-effort; never block the Wikidata link.
        });
    }

    document.addEventListener("click", function (event) {
        var link = event.target.closest("a[data-scout-qid]");
        if (link) trackVisit(link.dataset.scoutQid);
    });
})();
