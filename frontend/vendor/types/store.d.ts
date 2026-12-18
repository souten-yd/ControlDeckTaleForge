/** 小さな外部ストア。画面の外（通信・ホストの知らせ）からも書けるようにするため React の state に置かない。 */
export interface Store<T> {
    get(): T;
    set(next: Partial<T> | ((current: T) => Partial<T>)): void;
    subscribe(listener: () => void): () => void;
    /** 選んだ値が変わったときだけ描き直す。selector は同じ入力に同じ参照を返すこと。 */
    use<S>(selector: (state: T) => S): S;
}
export declare function createStore<T extends object>(initial: T): Store<T>;
