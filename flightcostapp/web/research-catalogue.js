(() => {
  const catalogue = document.querySelector(".research-catalogue");
  if (!catalogue) return;

  const filters = catalogue.querySelector(".rtopics");
  const picker = catalogue.querySelector("#research-topic");
  const preview = catalogue.querySelector("#research-preview");
  const headlines = catalogue.querySelector(".research-headlines");
  const rows = [...headlines.children];
  const topics = new Map([...filters.querySelectorAll("a[data-topic]")].map(link => [link.dataset.topic, link]));
  const localeLinks = document.querySelectorAll(".sh .lg a[hreflang]");
  const topicPrefix = "#topic-";
  let activeTopic = "all";
  let activeRow = rows[0];

  function showPreview(row) {
    if (row === activeRow) return;
    activeRow.firstElementChild.removeAttribute("aria-current");
    row.firstElementChild.setAttribute("aria-current", "true");
    const template = document.getElementById("research-preview-" + row.dataset.preview);
    preview.replaceChildren(template.content.cloneNode(true));
    activeRow = row;
  }

  function showTopic(topic) {
    if (topic === activeTopic) return;
    topics.get(activeTopic)?.removeAttribute("aria-current");
    topics.get(topic).setAttribute("aria-current", "true");
    picker.value = topic;
    activeTopic = topic;

    for (const row of rows) {
      row.hidden = topic !== "all" && row.dataset.topic !== topic;
    }
    showPreview(rows.find(row => !row.hidden));

    const hash = topic === "all" ? "" : topicPrefix + topic;
    for (const link of localeLinks) {
      link.hash = hash;
    }
  }

  function showLocationTopic() {
    const hash = window.location.hash;
    const topic = hash.startsWith(topicPrefix) ? hash.slice(topicPrefix.length) : "all";
    showTopic(topics.has(topic) ? topic : "all");
  }

  function selectTopic(topic) {
    if (topic === activeTopic) return;
    const url = new URL(window.location.href);
    url.hash = topic === "all" ? "" : topicPrefix + topic;
    window.history.pushState(null, "", url);
    showTopic(topic);
  }

  function plainClick(event) {
    return !event.defaultPrevented && event.button === 0
      && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey;
  }

  filters.addEventListener("click", event => {
    const link = event.target.closest("a[data-topic]");
    if (!link || !plainClick(event)) return;
    event.preventDefault();
    selectTopic(link.dataset.topic);
  });

  picker.addEventListener("change", () => selectTopic(picker.value));

  headlines.addEventListener("click", event => {
    const link = event.target.closest("a.research-headline");
    if (!link || !plainClick(event)) return;
    event.preventDefault();
    showPreview(link.parentElement);
    preview.scrollIntoView({block: "nearest"});
    preview.querySelector(".research-read").focus({preventScroll: true});
  });

  // The fragment links also work with JavaScript disabled, using the first
  // headline of each category as the anchor. With filtering, show the preview first.
  for (const row of rows) row.removeAttribute("id");
  showLocationTopic();
  window.addEventListener("hashchange", showLocationTopic);
  catalogue.classList.add("is-interactive");
})();
