import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const upstream = file => pathToFileURL(resolve("scripts/build", file)).href;
const { commonOpts, watch, IS_DEV, IS_REPORTER, IS_STANDALONE, IS_UPDATER_DISABLED } =
    await import(upstream("common.mjs"));
if (watch || IS_DEV || IS_REPORTER || IS_STANDALONE ||
    IS_UPDATER_DISABLED !== process.argv.includes("--disable-updater") ||
    commonOpts.bundle !== true || commonOpts.minify !== true ||
    commonOpts.sourcemap !== "external" || commonOpts.legalComments !== "linked") {
    throw new Error("Unexpected Vencord production build configuration");
}
