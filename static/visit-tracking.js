(function () {
    function trackVisit(qid) {
        if (!document.body.dataset.trackVisits || !qid) return;

        fetch("/api/tasks/visits", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ qid: qid }),
            keepalive: true
        }).catch(function () {
            // Visit tracking is best-effort.
        });
    }

    async function verifyAndOpen(link, pendingTab) {
        try {
            var response = await fetch("/api/tasks/verify", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    qid: link.dataset.scoutQid,
                    taskType: link.dataset.scoutTaskType,
                    gapLanguage: link.dataset.scoutGapLanguage || null
                })
            });

            var result = await response.json();

            if (!response.ok || result.status !== "still_open") {
                pendingTab.close();

                if (result.status === "already_resolved") {
                    alert("This task has already been completed on Wikidata. Please choose another task.");
                } else {
                    alert("Scout could not verify this task right now. Please try again shortly.");
                }

                return;
            }

            trackVisit(link.dataset.scoutQid);
            pendingTab.location.replace(link.href);

        } catch (error) {
            pendingTab.close();
            alert("Scout could not verify this task right now. Please check your connection and try again.");
        }
    }

    document.addEventListener("click", function (event) {
        if (!(event.target instanceof Element)) return;

        var link = event.target.closest("a[data-scout-qid]");
        if (!link) return;

        // Preserve normal browser behavior for modified and non-left clicks.
        if (
            event.button !== 0 ||
            event.ctrlKey ||
            event.metaKey ||
            event.shiftKey ||
            event.altKey
        ) {
            return;
        }

        event.preventDefault();

        if (link.dataset.verifying === "true") return;

        // Reserve the new tab during the original user click.
        var pendingTab = window.open("about:blank", "_blank");

        if (!pendingTab) {
            alert("Please allow pop-ups for Scout so the Wikidata task can open.");
            return;
        }

        pendingTab.opener = null;
        link.dataset.verifying = "true";

        verifyAndOpen(link, pendingTab).finally(function () {
            delete link.dataset.verifying;
        });
    });
})();
