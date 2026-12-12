import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/newsreader/400.css";
import "@fontsource/newsreader/400-italic.css";
import "@fontsource/newsreader/600.css";
import "@fontsource/courier-prime/400.css";
import "@fontsource/courier-prime/700.css";
import "./styles.css";
import { useAppData } from "./data";
import { Logo } from "./ui";
import { Story } from "./story/Story";
import { Studio } from "./studio/Studio";

function useRoute() {
  const read = () => (window.location.hash.startsWith("#/studio") ? "studio" : "story");
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const on = () => {
      const r = read();
      setRoute((prev) => {
        if (prev !== r) window.scrollTo(0, 0);
        return r;
      });
    };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

function App() {
  const { data, error } = useAppData();
  const route = useRoute();

  if (error) return <div className="loading">{error}</div>;
  if (!data) return <div className="loading">Loading Storm Lake...</div>;

  return (
    <>
      <header className="topbar">
        <a className="brand" href="#idea" aria-label="Trial Run, back to the start">
          <Logo />
        </a>
        <nav className="modes" aria-label="Mode">
          <a href="#idea" aria-current={route === "story" ? "page" : undefined}>
            Story
          </a>
          <a href="#/studio" aria-current={route === "studio" ? "page" : undefined}>
            Studio
          </a>
        </nav>
      </header>
      {route === "studio" ? <Studio data={data} /> : <Story data={data} />}
    </>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
