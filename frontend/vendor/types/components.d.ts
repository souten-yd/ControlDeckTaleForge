import { type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { type IconName } from "./icons";
import { type WaitInfo } from "./waits";
export declare const expertStore: import("./store").Store<{
    on: boolean;
}>;
export declare const useExpert: () => boolean;
export declare const setExpert: (on: boolean) => void;
export declare function ExpertSwitch({ compact }: {
    compact?: boolean;
}): import("react").JSX.Element;
/** エキスパートが切のとき、隠している項目の名前を 1 行で知らせ、その場で開けるようにする。 */
export declare function ExpertHint({ items }: {
    items: string[];
}): import("react").JSX.Element | null;
/** エキスパートのときだけ DOM に出す（切のときは hidden ではなく外す）。 */
export declare function ExpertOnly({ children, mark }: {
    children: ReactNode;
    mark?: boolean;
}): import("react").JSX.Element | null;
type ButtonVariant = "default" | "primary" | "ghost" | "danger" | "danger-solid";
export declare function Button({ variant, size, block, icon, children, type, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: ButtonVariant;
    size?: "sm";
    block?: boolean;
    icon?: IconName;
}): import("react").JSX.Element;
/** 文字を出さない丸いボタン。label は必ず渡す（読み上げ名と title になる）。 */
export declare function IconButton({ label, icon, variant, attention, ...props }: Omit<ButtonHTMLAttributes<HTMLButtonElement>, "aria-label"> & {
    label: string;
    icon: IconName;
    variant?: "soft" | "primary";
    attention?: boolean;
}): import("react").JSX.Element;
export declare function Field({ label, hint, action, children, htmlFor }: {
    label: ReactNode;
    hint?: ReactNode;
    action?: ReactNode;
    children: ReactNode;
    htmlFor?: string;
}): import("react").JSX.Element;
export declare function TextInput(props: InputHTMLAttributes<HTMLInputElement>): import("react").JSX.Element;
export declare function TextArea(props: TextareaHTMLAttributes<HTMLTextAreaElement>): import("react").JSX.Element;
export interface Option<T extends string = string> {
    value: T;
    label: string;
    disabled?: boolean;
}
export declare function Select<T extends string = string>({ options, value, onChange, ...props }: Omit<SelectHTMLAttributes<HTMLSelectElement>, "onChange" | "value"> & {
    options: Option<T>[];
    value: T;
    onChange: (value: T) => void;
}): import("react").JSX.Element;
export declare function Checkbox({ checked, onChange, children, disabled, id }: {
    checked: boolean;
    onChange: (checked: boolean) => void;
    children: ReactNode;
    disabled?: boolean;
    id?: string;
}): import("react").JSX.Element;
export declare function Switch({ checked, onChange, label, disabled }: {
    checked: boolean;
    onChange: (checked: boolean) => void;
    label: string;
    disabled?: boolean;
}): import("react").JSX.Element;
export interface Choice<T extends string | number = string> {
    value: T;
    label: string;
    icon?: IconName;
    disabled?: boolean;
}
/** 名前付きの選択肢（1 つ選ぶ）。生の数値や ID を打たせない所に使う。 */
export declare function Chips<T extends string | number>({ label, choices, value, onChange, disabled }: {
    label: string;
    choices: Choice<T>[];
    value: T;
    onChange: (value: T) => void;
    disabled?: boolean;
}): import("react").JSX.Element;
/** 複数選べる選択肢。 */
export declare function ToggleChips<T extends string>({ label, choices, values, onChange, min }: {
    label: string;
    choices: Choice<T>[];
    values: T[];
    onChange: (values: T[]) => void;
    min?: number;
}): import("react").JSX.Element;
export declare function Tabs<T extends string>({ label, tabs, value, onChange, scroll }: {
    label: string;
    tabs: Choice<T>[];
    value: T;
    onChange: (value: T) => void;
    scroll?: boolean;
}): import("react").JSX.Element;
export interface Purpose<T extends string = string> {
    id: T;
    label: string;
    icon: IconName;
    expert?: boolean;
    attention?: boolean;
}
/** 目的ごとの入口（絵 + 名前）。エキスパートだけの入口は破線で区別する。 */
export declare function PurposeBar<T extends string>({ label, items, value, onChange, hidden }: {
    label: string;
    items: Purpose<T>[];
    value: T;
    onChange: (value: T) => void; /** エキスパートで開く入口の名前。あれば、最後に「ほかの機能」の入口を出す。 */
    hidden?: string[];
}): import("react").JSX.Element;
export declare function Card({ children, tone, pad, ...props }: {
    children: ReactNode;
    tone?: "sunk";
    pad?: "none";
} & React.HTMLAttributes<HTMLDivElement>): import("react").JSX.Element;
export declare function Stack({ children, gap, ...props }: {
    children: ReactNode;
    gap?: 1 | 2 | 5;
} & React.HTMLAttributes<HTMLDivElement>): import("react").JSX.Element;
export declare function Row({ children, wrap, align, justify, ...props }: {
    children: ReactNode;
    wrap?: boolean;
    align?: "start";
    justify?: "between" | "end";
} & React.HTMLAttributes<HTMLDivElement>): import("react").JSX.Element;
export declare function Section({ title, hint, action, children }: {
    title: ReactNode;
    hint?: ReactNode;
    action?: ReactNode;
    children: ReactNode;
}): import("react").JSX.Element;
export declare function EmptyState({ children, action }: {
    children: ReactNode;
    action?: ReactNode;
}): import("react").JSX.Element;
export declare function Badge({ tone, children }: {
    tone?: "ok" | "warn" | "danger" | "accent";
    children: ReactNode;
}): import("react").JSX.Element;
export declare function Facts({ items }: {
    items: [string, ReactNode][];
}): import("react").JSX.Element;
/** 知らせ（失敗・注意・完了）。出口の操作を 1 つ以上添えられる。 */
export declare function Notice({ tone, children, actions }: {
    tone?: "info" | "danger" | "warn" | "ok";
    children: ReactNode;
    actions?: ReactNode;
}): import("react").JSX.Element;
/** 失敗を利用者の言葉 1 文にして出す。error が空なら何も出さない。 */
export declare function ErrorNotice({ error, actions }: {
    error: unknown;
    actions?: ReactNode;
}): import("react").JSX.Element | null;
/** 一覧の 1 行（設定・声・準備の行）。 */
export declare function ListItem({ title, sub, side, children, stack, align }: {
    title: ReactNode;
    sub?: ReactNode;
    side?: ReactNode;
    children?: ReactNode;
    stack?: boolean;
    align?: "start";
}): import("react").JSX.Element;
export declare function List({ children }: {
    children: ReactNode;
}): import("react").JSX.Element;
export declare function Progress({ value, tone }: {
    value: number | null;
    tone?: "wait";
}): import("react").JSX.Element;
/** 待ちの理由・順番・見込み。生の英語や enum は出さない。 */
export declare function WaitNotice({ wait }: {
    wait: WaitInfo;
}): import("react").JSX.Element;
export type JobState = "queued" | "waiting" | "running" | "succeeded" | "failed" | "canceled";
export interface JobView {
    id: string;
    title: string;
    subtitle?: string;
    state: JobState;
    /** 0〜1。分からなければ null。 */
    progress: number | null;
    /** 実行中の段の説明（利用者の言葉になっているものだけ）。 */
    message?: string;
    wait?: WaitInfo | null;
    error?: unknown;
    cancelRequested?: boolean;
}
export declare const isActiveJob: (job: Pick<JobView, "state">) => boolean;
export declare function JobBadge({ state }: {
    state: JobState;
}): import("react").JSX.Element;
/** ジョブ 1 件。実行中は進捗と中止、待ちは理由、失敗は 1 文と出口、を同じ形で出す。 */
export declare function JobCard({ job, onCancel, actions, compact }: {
    job: JobView;
    onCancel?: (id: string) => void;
    actions?: ReactNode;
    compact?: boolean;
}): import("react").JSX.Element;
/** どの画面にいても見える、実行中の仕事の小さな帯。押すと状況へ行く。 */
export declare function MiniProgress({ job, count, onOpen, onCancel }: {
    job: JobView;
    count: number;
    onOpen: () => void;
    onCancel?: (id: string) => void;
}): import("react").JSX.Element;
export interface MenuItem {
    id: string;
    label: string;
    icon?: IconName;
    tone?: "danger";
    disabled?: boolean;
    onSelect: () => void;
}
export declare function MenuButton({ label, items, icon }: {
    label: string;
    items: MenuItem[];
    icon?: IconName;
}): import("react").JSX.Element;
export declare function Sheet({ open, onClose, title, children, footer, size, dismissible }: {
    open: boolean;
    onClose: () => void;
    title: string;
    children: ReactNode;
    footer?: ReactNode;
    size?: "lg";
    dismissible?: boolean;
}): import("react").JSX.Element | null;
interface ConfirmRequest {
    title: string;
    body?: string;
    confirmLabel?: string;
    tone?: "danger" | "primary";
    resolve: (value: boolean) => void;
}
/** 取り消せない操作の前に必ず挟む。`await confirmDialog(...)` が true のときだけ進める。 */
export declare function confirmDialog(request: Omit<ConfirmRequest, "resolve">): Promise<boolean>;
/** 画面内の短い知らせ。終端（成功・失敗）にだけ使う。ホストの中ではホストの通知を優先する。 */
export declare function toast(text: string, tone?: "danger"): void;
export declare function Overlays(): import("react").JSX.Element;
/** 音は押されるまで取りに行かない（一覧を開いただけで全件を取得させない。iOS は preload を守らない）。 */
export declare function LazyAudio({ src, label }: {
    src: string;
    label?: string;
}): import("react").JSX.Element;
export interface AssetView {
    id: string;
    title: string;
    tags: string[];
    meta?: string;
    badge?: ReactNode;
}
export declare function AssetCard({ asset, media, menu, selecting, selected, onToggle }: {
    asset: AssetView;
    media?: ReactNode;
    menu?: MenuItem[];
    selecting?: boolean;
    selected?: boolean;
    onToggle?: (id: string) => void;
}): import("react").JSX.Element;
export declare function AssetGrid({ children }: {
    children: ReactNode;
}): import("react").JSX.Element;
/** 複数選択の帯。選んだ数と、まとめて行う操作。 */
export declare function SelectionBar({ count, onAll, onNone, children }: {
    count: number;
    onAll: () => void;
    onNone: () => void;
    children: ReactNode;
}): import("react").JSX.Element;
export interface NavItem<T extends string = string> {
    id: T;
    label: string;
    icon: IconName;
    count?: number;
}
/** 画面の殻。上にタイトル・ナビ・エキスパート・設定、携帯ではナビが下のタブになる。 */
export declare function Shell<T extends string>({ title, nav, current, onNavigate, settingsActive, onSettings, settingsAttention, mini, children }: {
    title: string;
    nav: NavItem<T>[];
    current: T | null;
    onNavigate: (id: T) => void;
    settingsActive: boolean;
    onSettings: () => void;
    settingsAttention?: boolean;
    mini?: ReactNode;
    children: ReactNode;
}): import("react").JSX.Element;
export {};
