#!/bin/sh
printf 'Content-Type: text/plain\r\n'
mode=$(cat /tmp/mode)
case "$SCRIPT_NAME" in
  /drcom/chkstatus)
    case "$mode" in
      redirect) printf 'Status: 302 Found\r\nLocation: https://w.seu.edu.cn:804/eportal/portal/login\r\n';;
      error) printf 'Status: 503 Error\r\n';;
    esac
    printf '\r\n'
    case "$mode" in
      online) printf 'seucheck({"result":1,"msg":"\326\320"});';;
      bad) echo 'seucheck({"result":false})';;
      html) echo '<html>error</html>';;
      broken) echo 'seucheck({)';;
      *) echo 'seucheck({"result":"0"});';;
    esac;;
  /eportal/portal/login)
    echo "$QUERY_STRING" >>/tmp/submitted
    [ "$mode" = success ] && echo online >/tmp/mode
    printf '\r\ndr1003({"result":1})';;
  *) printf '\r\n'
    case "$mode" in
      reachable|online) echo 'Microsoft Connect Test';;
      race1) echo race2 >/tmp/mode; echo portal;;
      race2) echo online >/tmp/mode; echo portal;;
      *) echo portal;;
    esac;;
esac
