// @ts-check
// Document Viewer page. Links to a document load it from the extension's `viewer`
// endpoint into the page, rather than reloading the page as Fava would, which would
// scroll and collapse the list. The up and down arrow keys move through the list.

/** @type {import("fava/extension-api").ExtensionModule} */
export default {
  onExtensionPageLoad(ctx) {
    const page = document.getElementById("document-viewer");
    const viewer = document.getElementById("dv-viewer");
    if (!page || !viewer) {
      return;
    }
    // The latest document asked for, in case an earlier one takes longer to load.
    let latest = "";

    /** @param {HTMLAnchorElement} link */
    const show = async (link) => {
      const { href } = link;
      latest = href;
      const params = new URL(href).searchParams;
      const response = /** @type {Response} */ (
        await ctx.api.request("viewer", "GET", Object.fromEntries(params), undefined, "raw")
      );
      const html = await response.text();
      if (latest !== href) {
        return;
      }
      if (!response.ok) {
        viewer.textContent = "This document could not be loaded.";
        return;
      }
      viewer.innerHTML = html;
      viewer.scrollTo(0, 0);
      if (href !== window.location.href) {
        history.pushState(null, "", href);
      }
      for (const item of page.querySelectorAll("a[data-document]")) {
        const selected = item.getAttribute("data-document") === params.get("document");
        item.toggleAttribute("aria-current", selected);
      }
      // Keep the document when switching how the list is grouped.
      for (const tab of page.querySelectorAll("a[data-by]")) {
        if (tab instanceof HTMLAnchorElement) {
          const url = new URL(tab.href);
          for (const name of ["document", "raw"]) {
            url.searchParams.delete(name);
            const value = params.get(name);
            if (value) {
              url.searchParams.set(name, value);
            }
          }
          tab.href = url.href;
        }
      }
    };

    page.addEventListener("click", (event) => {
      const link = event.target instanceof Element && event.target.closest("a[data-show]");
      const modified = event.ctrlKey || event.metaKey || event.shiftKey || event.altKey;
      if (link instanceof HTMLAnchorElement && !modified) {
        event.preventDefault();
        void show(link);
      }
    });

    page.addEventListener("keydown", (event) => {
      const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
      const current = document.activeElement;
      if (!step || !current?.matches("a[data-document]")) {
        return;
      }
      // Leave out those in collapsed groups.
      const links = [...page.querySelectorAll("details[open] a[data-document]")];
      const next = links[links.indexOf(current) + step];
      if (next instanceof HTMLAnchorElement) {
        event.preventDefault();
        next.focus();
        void show(next);
      }
    });
  },
};
