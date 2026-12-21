const fs=require("fs");
const p="C:/Users/ljadmin/.miantuan/profiles/desktop/cordis.patch.yml";
const txt=fs.readFileSync(p,"utf8");
// 用 app 自带的 yaml 解析器验证
let yaml=null;
for (const c of ["C:/Users/ljadmin/.miantuan/新建文件夹/resources/app.asar.unpacked/node_modules/yaml","C:/Users/ljadmin/.miantuan/profiles/desktop/node_modules/yaml"]) {
  try { yaml=require(c); console.log("yaml from",c); break; } catch(e){}
}
if(!yaml){ console.log("no yaml lib"); process.exit(0); }
const docs=yaml.parse(txt);
console.log("top-level entries:", docs.length);
const ids=docs.map(d=>d&&d.id).filter(Boolean);
console.log("llm-pi-ai idx:", ids.indexOf("llm-pi-ai"), "theme-endfield idx:", ids.indexOf("theme-endfield"));
const llm=docs.find(d=>d&&d.id==="llm-pi-ai");
console.log("providers:", Object.keys(llm.config.providers));
console.log("shentong models:", llm.config.providers.shentong.models.map(m=>m.id).join(","));
console.log("shentong apiKeyEnv:", llm.config.providers.shentong.apiKeyEnv);
console.log("theme palette:", docs.find(d=>d&&d.id==="theme-endfield").config.palette);
