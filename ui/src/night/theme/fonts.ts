// Night typography: Geist for text, Geist Mono for labels and [[wikilinks]], Instrument Serif
// italic for one emotional line per page. The weight files declare every subset with a
// unicode-range, so the browser downloads only the latin, latin-ext or vietnamese files the page's
// text needs (the per-subset files have no unicode-range and would all download). Geist and Geist
// Mono have a vietnamese subset. Instrument Serif has only latin and latin-ext upstream: Vietnamese
// letters it lacks (ạ, ả, ặ, ệ…) fall back to the system serif.
import "@fontsource/geist/400.css";
import "@fontsource/geist/500.css";
import "@fontsource/geist/600.css";
import "@fontsource/geist-mono/400.css";
import "@fontsource/geist-mono/500.css";
import "@fontsource/instrument-serif/400.css";
import "@fontsource/instrument-serif/400-italic.css";
