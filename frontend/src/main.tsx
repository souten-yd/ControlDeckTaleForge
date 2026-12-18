import { createRestBackend, setBackend } from "./api";
import { boot } from "./app";

setBackend(createRestBackend());
boot();
