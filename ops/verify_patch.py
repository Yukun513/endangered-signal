import yaml, sys, io
p = r"C:\Users\ljadmin\.miantuan\profiles\desktop\cordis.patch.yml"
with io.open(p, encoding="utf-8") as f:
    docs = yaml.safe_load(f)
print("top-level entries:", len(docs))
ids = [d.get("id") for d in docs if isinstance(d, dict)]
print("has llm-pi-ai:", "llm-pi-ai" in ids, "| theme-endfield:", "theme-endfield" in ids)
print("duplicate ids:", sorted({i for i in ids if ids.count(i) > 1}))
llm = next(d for d in docs if d.get("id") == "llm-pi-ai")
provs = llm["config"]["providers"]
print("providers:", list(provs))
st = provs["shentong"]
print("shentong: api=%s baseURL=%s apiKeyEnv=%s" % (st.get("api"), st.get("baseURL"), st.get("apiKeyEnv")))
print("shentong models:", [m["id"] for m in st["models"]])
th = next(d for d in docs if d.get("id") == "theme-endfield")
print("theme:", th["config"])
