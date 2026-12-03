// Runs once, when the mongo data volume is first initialised (as the root user).
// Creates the least-privilege user the API connects with: readWrite on the app
// database only (enough for queries and index creation), no admin rights.
const dbName = process.env.MONGO_DB || "pitch";
const user = process.env.MONGO_APP_USERNAME;
const pwd = process.env.MONGO_APP_PASSWORD;
if (!user || !pwd) {
  throw new Error("MONGO_APP_USERNAME and MONGO_APP_PASSWORD must be set");
}
db.getSiblingDB(dbName).createUser({
  user,
  pwd,
  roles: [{ role: "readWrite", db: dbName }],
});
print(`Created app user '${user}' with readWrite on '${dbName}'`);
