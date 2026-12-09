// CloudFront Function (viewer request): every host other than setsunaya.com
// (kamutiv.com, www.kamutiv.com, offline.kamutiv.com, www.setsunaya.com)
// redirects to https://setsunaya.com, keeping the path and query string.
function handler(event) {
  var request = event.request;
  var host = request.headers.host ? request.headers.host.value : '';
  if (host === 'setsunaya.com') {
    return request;
  }
  var parts = [];
  for (var key in request.querystring) {
    var item = request.querystring[key];
    var values = item.multiValue ? item.multiValue : [item];
    for (var i = 0; i < values.length; i++) {
      parts.push(key + (values[i].value ? '=' + values[i].value : ''));
    }
  }
  var location = 'https://setsunaya.com' + request.uri + (parts.length ? '?' + parts.join('&') : '');
  return {
    // Permanent: browsers cache this indefinitely. Search Console's change of
    // address needs it. Verified as a 302 first (Phase 3).
    statusCode: 301,
    statusDescription: 'Moved Permanently',
    headers: { location: { value: location } }
  };
}
