/** Forge UI Kit — ControlDeck の Add-on（SonicForge / MediaForge）共通の UI の土台。
 *
 *  1 枚にまとめた `vendor/forge-kit.js`（グローバル `ForgeKit`）と `vendor/forge-kit.css` を
 *  各 Add-on が同じ中身で持つ。React もこの中に入っていて、Add-on の画面はこれを使う
 *  （Add-on 側のバンドルに React を二重に入れない）。 */
import "./messages";
import * as React from "react";
import * as ReactDOMClient from "react-dom/client";
import * as ReactJsxRuntime from "react/jsx-runtime";
export declare const VERSION = "1.0.0";
export { React, ReactDOMClient, ReactJsxRuntime };
export * from "./store";
export * from "./i18n";
export * from "./format";
export * from "./theme";
export * from "./host";
export * from "./transport";
export * from "./prefs";
export * from "./errors";
export * from "./waits";
export * from "./icons";
export * from "./components";
/** React を使っていない既存の画面へ部品を 1 つ差し込む（段階的な移行用）。戻り値で外す。 */
export declare function mount(node: React.ReactNode, container: Element): () => void;
