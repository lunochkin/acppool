import "./index.css";
import "./board.js";  // setupPool, before anything draws
import { createRoot } from "react-dom/client";
import { App } from "./App.js";

createRoot(document.getElementById("root")!).render(<App />);
