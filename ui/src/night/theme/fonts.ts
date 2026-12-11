// Night typography: Geist for text, Geist Mono for labels and [[wikilinks]], Newsreader italic
// for one emotional line per page. The weight files declare every subset with a unicode-range, so
// the browser downloads only the latin, latin-ext or vietnamese files the page's text needs.
// Geist, Geist Mono and Newsreader all include the vietnamese subset so accented Vietnamese words
// render cleanly without mixed fallback glyphs.
import "@fontsource/geist/400.css";
import "@fontsource/geist/500.css";
import "@fontsource/geist/600.css";
import "@fontsource/geist-mono/400.css";
import "@fontsource/geist-mono/500.css";
import "@fontsource/newsreader/400.css";
import "@fontsource/newsreader/400-italic.css";
