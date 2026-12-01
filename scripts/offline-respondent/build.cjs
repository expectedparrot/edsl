// node scripts/offline-respondent/build.cjs ../coopr/frontend
// Rebuild from Coopr's installed frontend dependencies. No Node dependency at export time.
const fs = require("node:fs");
const path = require("node:path");
const {createRequire} = require("node:module");
const {gzipSync} = require("node:zlib");
const frontend = path.resolve(process.argv[2]);
const fromFrontend = createRequire(path.join(frontend, "package.json"));
const respond = path.join(frontend, "src/components/Respond/routes/HumanSurveyId");
const entry = path.join(__dirname, "page.tsx");
const out = path.resolve(__dirname, "../../edsl/surveys/offline");
const read = file => fs.readFileSync(file, "utf8");

async function build() {
  const esbuild = fromFrontend("esbuild");
  const result = await esbuild.build({
    entryPoints: [entry], bundle: true, format: "iife", globalName: "EDSLRespondent",
    platform: "browser", target: "es2021", minify: true, jsx: "automatic",
    legalComments: "eof", write: false, metafile: true, outfile: "respond.js",
    define: {"process.env.NODE_ENV": '"production"'},
    alias: {"@respond": respond, "@": path.join(frontend, "src")},
    nodePaths: [path.join(frontend, "node_modules")],
    loader: {".woff2":"dataurl", ".woff":"dataurl", ".ttf":"dataurl"},
    plugins: [{name: "local-questions", setup(build) {
      // These imports serve online-only branches of Questions.tsx. Tree shaking
      // must remove every one; assert below that no external imports survive.
      build.onResolve({filter: /(?:useGcsUpload|QuestionFileUpload\/FileUploadDropZone|QuestionInterview\/Interview$|QuestionEDSLObjectTabs|MacroObjectPreviewModal|paste-from-clipboard|usePollyObjectsAPI|usePollyHumanAPI|hooks\/useClipboard|\.\/surveyScript$)/},
        args => ({path: args.path, external: true, sideEffects: false}));
      build.onLoad({filter: /\/HumanSurveyId\/Questions\.tsx$/}, args => ({
        contents: read(args.path) + "\nexport {ControlledDictQuestion, ControlledDistributionQuestion, ControlledEditQuestion, ControlledDropdownQuestion};",
        loader: "tsx", resolveDir: path.dirname(args.path),
      }));
    }}],
  });
  for (const output of Object.values(result.metafile.outputs))
    if (output.imports.some(i => i.external)) throw Error("Unexpected external renderer import: " + JSON.stringify(output.imports));
  const config = fromFrontend("tailwindcss/loadConfig")(path.join(frontend, "tailwind.config.js"));
  config.content = [entry, path.join(respond, "*.{ts,tsx}"), path.join(respond, "Question*/**/*.{ts,tsx}"),
    path.join(frontend, "src/components/ui/**/*.{ts,tsx}")];
  const postcss = fromFrontend("postcss");
  const stylesheet = await postcss([fromFrontend("tailwindcss")(config)]).process(
    read(path.join(frontend, "src/index.css")), {from: path.join(frontend, "src/index.css")});
  const css = result.outputFiles.find(f => f.path.endsWith(".css")).text + stylesheet.css;
  const compact = await esbuild.transform(css, {loader: "css", minify: true, legalComments: "eof"});
  for (const [suffix, source] of [["css", compact.code], ["js", result.outputFiles.find(f => f.path.endsWith(".js")).text]]) {
    fs.writeFileSync(path.join(out, "app.respond." + suffix + ".gz"), gzipSync(source, {level: 9}));
  }
}
build().catch(err => { console.error(err); process.exitCode = 1; });
