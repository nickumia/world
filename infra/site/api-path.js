// CloudFront Function (viewer request) on /api/<name>/*: drops the first two
// parts of the path, so /api/tools/nutrition reaches the tools' API as
// /nutrition. The behavior (main.tf) has already picked the API by name.
function handler(event) {
  var request = event.request;
  request.uri = request.uri.replace(/^\/api\/[^/]+/, '') || '/';
  return request;
}
