// the scripts that start LiteRT's WebAssembly come without types
declare module "@litertjs/core/wasm/*.js" {
  const factory: unknown;
  export default factory;
}
