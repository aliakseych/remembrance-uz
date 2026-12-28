// What depends on the domain a visitor came through.

// The language of a first visit; an address with a language and a saved choice come first.
export const SITE_LANGUAGE = {
  "xotira-abadiy.uz": "uz", "www.xotira-abadiy.uz": "uz", "remembrance.uz": "ru", "www.remembrance.uz": "ru",
};
// Hosts that show only the API documentation, at their root.
export const DOCS_HOSTS = new Set(["docs.xotira-abadiy.uz", "docs.remembrance.uz"]);

export const apiTitle = (host) => `${host.endsWith("xotira-abadiy.uz") ? "Xotira abadiy" : "Remembrance"} — Open API`;
