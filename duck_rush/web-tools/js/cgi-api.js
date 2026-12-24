/**
 * 通用 WSGI 客户端：/api/wsgi/<name>.py?<query>（支持子目录 /api/wsgi/<group>/<name>.py）
 *
 * path 到脚本的映射规则：/api/md/browse -> md_browse.py、/api/scripts/files -> scripts_files.py。
 * 也可通过 spec.script 直接指定带子目录的脚本名。请求体经 HTTP body 透传；
 * 响应结构为 {success, code, data, message}。
 */
(function (global) {
    'use strict';

    /** 把业务 path 映射为 wsgi 脚本名。 */
    function scriptNameFor(path) {
        var name = String(path || '').replace(/^\/api\//, '').replace(/^\/+|\/+$/g, '');
        name = name.replace(/\//g, '_');
        return name + '.py';
    }

    /** 构造脚本 CGI 的 URL；spec.url 可直连进程内路由，query 作为查询参数。 */
    function urlFor(spec) {
        if (spec.url) {
            return spec.url;
        }
        var script = spec.script || scriptNameFor(spec.path);
        var query = spec.query || {};
        var params = new URLSearchParams();
        Object.keys(query).forEach(function (key) {
            if (query[key] !== null && query[key] !== undefined) {
                params.append(key, query[key]);
            }
        });
        var url = '/api/wsgi/' + script;
        var qs = params.toString();
        return qs ? url + '?' + qs : url;
    }

    /** 把请求体转成 fetch 可发送的类型；普通对象序列化为 JSON。 */
    function prepareBody(body, headers) {
        if (body === undefined || body === null) {
            return undefined;
        }
        if (typeof body === 'string' || body instanceof Blob ||
            body instanceof ArrayBuffer || body instanceof FormData ||
            body instanceof URLSearchParams) {
            return body;
        }
        if (!headers['Content-Type'] && !headers['content-type']) {
            headers['Content-Type'] = 'application/json';
        }
        return JSON.stringify(body);
    }

    /** 发起一次 CGI 调用，返回 payload.data；失败抛出带 message 的错误。 */
    function call(spec) {
        var method = (spec.method || 'GET').toUpperCase();
        var headers = Object.assign({}, spec.headers || {});
        var options = { method: method, headers: headers };
        if (method !== 'GET') {
            var body = prepareBody(spec.body, headers);
            if (body !== undefined) {
                options.body = body;
            }
        }
        return fetch(urlFor(spec), options).then(function (response) {
            return response.json().then(function (payload) {
                if (!response.ok || !payload || !payload.success) {
                    throw new Error((payload && payload.message) || ('请求失败: ' + response.status));
                }
                return payload.data;
            });
        });
    }

    function blobToBase64(blob) {
        return new Promise(function (resolve, reject) {
            var reader = new FileReader();
            reader.onload = function () {
                var value = String(reader.result || '');
                var comma = value.indexOf(',');
                resolve(comma >= 0 ? value.substring(comma + 1) : value);
            };
            reader.onerror = function () { reject(reader.error); };
            reader.readAsDataURL(blob);
        });
    }

    /** 兼容旧式 (path, params, options) 的请求封装。 */
    function apiRequest(path, params, options) {
        var spec = {
            path: path,
            method: (options && options.method) || 'GET',
            query: params || {},
            headers: (options && options.headers) || {}
        };
        var body = options && options.body;
        if (body !== undefined && body !== null && body !== '') {
            spec.body = body;
        }
        return call(spec);
    }

    global.DuckCgi = {
        scriptNameFor: scriptNameFor,
        urlFor: urlFor,
        call: call,
        apiRequest: apiRequest,
        blobToBase64: blobToBase64
    };
})(window);
