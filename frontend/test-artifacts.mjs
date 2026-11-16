import { createRequire } from "node:module";
import { join } from "node:path";
const require = createRequire(import.meta.url);

export function validationArtifacts(mode) {
  if (mode !== "test" && !process.env.CLASSCUE_TEST_RUN_DIR) return undefined;
  const helper = process.env.CLASSCUE_TEST_SOURCE_ROOT
    ? join(process.env.CLASSCUE_TEST_SOURCE_ROOT, "tests/artifacts.cjs") : "../tests/artifacts.cjs";
  return require(helper).artifactDir("frontend", mode);
}
