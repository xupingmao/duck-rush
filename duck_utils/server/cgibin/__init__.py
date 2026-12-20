"""按请求拉起的 CGI 入口脚本集合。

统一入口 ``api_cgi_util`` 对应 ``/cgi-bin/api.cgi``：base64 解码 command，
执行 shell 命令并返回 ``duck_utils.server.cgi_util.ApiResult`` 结构。
脚本名以 ``_util.py`` 结尾，避免被 install.py / duck list 误注册为 CLI 命令。
"""
