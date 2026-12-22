import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { connect, useView } from "./api";
import { App } from "./App";
import "./style.css";

function Live() {
  const view = useView();
  return view && <App view={view} />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Live />
  </StrictMode>,
);
void connect();
