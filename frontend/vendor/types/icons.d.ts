import type { SVGProps } from "react";
/** 線の絵（24px・線幅 1.7）。Add-on をまたいで同じ意味に同じ絵を使う。 */
declare const PATHS: Record<string, string[]>;
export type IconName = keyof typeof PATHS | string;
export declare function Icon({ name, ...props }: {
    name: IconName;
} & SVGProps<SVGSVGElement>): import("react").JSX.Element;
export declare const ICON_NAMES: string[];
export {};
