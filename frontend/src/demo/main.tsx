import { setBackend } from "../api";
import { boot } from "../app";
import { createDemoBackend } from "./backend";

setBackend(createDemoBackend());
boot();
