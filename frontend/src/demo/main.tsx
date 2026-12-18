import { setBackend } from "../api";
import { boot } from "../app";
import { createDemoBackend } from "./backend";
import { StatusView } from "./status";

setBackend(createDemoBackend());
boot({ status: () => <StatusView /> });
