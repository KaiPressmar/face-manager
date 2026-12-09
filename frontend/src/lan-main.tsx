import React from "react";
import ReactDOM from "react-dom/client";
import LanApp, { takeInvitation } from "./components/lan/LanApp";
import { applyTheme, watchSystemTheme } from "./utils/theme";

import "./styles/theme.css";
import "./styles/global.css";
import "./styles/neon.css";
import "./styles/responsive.css";

const invitation = takeInvitation();
applyTheme("system", null);
watchSystemTheme();
ReactDOM.createRoot(document.getElementById("root")!).render(<LanApp invitation={invitation} />);
