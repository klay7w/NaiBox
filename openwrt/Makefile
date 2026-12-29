include $(TOPDIR)/rules.mk

PKG_NAME:=naibox
PKG_VERSION:=1.0.0_beta1
PKG_RELEASE:=1
PKG_LICENSE:=LicenseRef-MITNC-1.0
NAIBOX_VERSION:=$(subst _beta,-beta.,$(PKG_VERSION))

include $(INCLUDE_DIR)/package.mk

define Package/naibox
  SECTION:=net
  CATEGORY:=Network
  TITLE:=NaiBox SEU-WLAN login and reconnect $(NAIBOX_VERSION)
  PKGARCH:=all
  DEPENDS:=+curl +ca-bundle +ucode +ucode-mod-fs +ucode-mod-ubus +ucode-mod-uci
endef

define Package/naibox/conffiles
/etc/config/naibox
endef

define Build/Compile
	$(if $(NAIBOX_ESBUILD),$(NAIBOX_ESBUILD) --minify --charset=utf8 --loader=js,cat) < ./luci/naibox.js > $(PKG_BUILD_DIR)/naibox.js
	$(if $(NAIBOX_ESBUILD),$(NAIBOX_ESBUILD) --minify --charset=utf8 --loader=css,cat) < ./luci/naibox.css > $(PKG_BUILD_DIR)/naibox.css
	$(SED) 's/@NAIBOX_VERSION@/$(NAIBOX_VERSION)/g' $(PKG_BUILD_DIR)/naibox.js
	$(foreach f,src/naibox.uc src/station.uc luci/rpc.uc,sed -e 's/^[[:blank:]]*//' -e '/^\/\//d' -e '/^./!d' $(f) > $(PKG_BUILD_DIR)/$(notdir $(f)) || exit 1;)
endef

define Package/naibox/install
	$(INSTALL_DIR) $(1)/etc/config $(1)/etc/init.d $(1)/usr/sbin $(1)/usr/share/ucode/naibox
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/station.uc $(1)/usr/share/ucode/naibox/station.uc
	$(INSTALL_CONF) ./files/naibox.config $(1)/etc/config/naibox
	$(INSTALL_BIN) ./files/naibox.init $(1)/etc/init.d/naibox
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/naibox.uc $(1)/usr/sbin/naibox
endef

define Package/luci-app-naibox
  SECTION:=luci
  CATEGORY:=LuCI
  TITLE:=NaiBox dashboard $(NAIBOX_VERSION)
  PKGARCH:=all
  DEPENDS:=+naibox +luci-base +rpcd-mod-ucode +rpcd-mod-iwinfo
endef

define Package/luci-app-naibox/install
	$(INSTALL_DIR) $(1)/usr/share/luci/menu.d $(1)/usr/share/rpcd/acl.d $(1)/usr/share/rpcd/ucode
	$(INSTALL_DIR) $(1)/www/luci-static/resources/view
	$(INSTALL_DATA) ./luci/menu.json $(1)/usr/share/luci/menu.d/luci-app-naibox.json
	$(INSTALL_DATA) ./luci/acl.json $(1)/usr/share/rpcd/acl.d/luci-app-naibox.json
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/rpc.uc $(1)/usr/share/rpcd/ucode/naibox
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/naibox.js $(1)/www/luci-static/resources/view/naibox.js
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/naibox.css $(1)/www/luci-static/resources/naibox.css
endef

$(eval $(call BuildPackage,naibox))
$(eval $(call BuildPackage,luci-app-naibox))
