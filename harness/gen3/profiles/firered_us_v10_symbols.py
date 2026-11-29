# GENERATED FILE. Do not edit by hand: re-run tools/gen_symbols.py.
#
# Addresses come from the pret decompilation symbol file, not from memory or wikis.
#   Source sym file:       pokefirered.sym
#   Sym file SHA-1:        4297ff1532492f2932f95663d1614f93ecbe3cef
#   pret commit (sym):     3b401eaf14f193946899eb7c056d5ac02a470126
#   pret commit (source):  e93eb12a336fb97df420b0961753d8a3713c9fcc
#   Target ROM:            Pokemon FireRed (US) v1.0
#   Game code / revision:  BPRE / 0
#   Target ROM SHA-1:      41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc
#
# Notes:
# - SYMBOLS maps name -> (address, size). size is None when the sym file gives 0.
# - A trailing comment shows the sym scope: 'g' global, 'l' file-local (static).
#   An alias (a name that occurs at several addresses, requested by address) also
#   names the original symbol: '# l HandleInputChooseAction'.
# - Save blocks move in RAM: read through gSaveBlock1Ptr / gSaveBlock2Ptr /
#   gPokemonStoragePtr every time. Never cache what they point at.
# - Functions (addresses 0x08......) are Thumb. A function pointer stored in RAM
#   (for example gMain.callback2) has bit 0 set, so compare it with address | 1.

SOURCE_SYM_FILE = 'pokefirered.sym'
SOURCE_SYM_SHA1 = '4297ff1532492f2932f95663d1614f93ecbe3cef'
PRET_COMMIT = '3b401eaf14f193946899eb7c056d5ac02a470126'
PRET_SOURCE_COMMIT = 'e93eb12a336fb97df420b0961753d8a3713c9fcc'
GAME_CODE = 'BPRE'
REVISION = 0
ROM_SHA1 = '41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc'

SYMBOLS = {
    "RomHeaderGameCode":                                          (0x080000AC, None),  # g
    "RomHeaderSoftwareVersion":                                   (0x080000BC, None),  # g
    "gSaveBlock1Ptr":                                             (0x03005008, 0x4),  # g
    "gSaveBlock2Ptr":                                             (0x0300500C, 0x4),  # g
    "gPokemonStoragePtr":                                         (0x03005010, 0x4),  # g
    "gPlayerParty":                                               (0x02024284, 0x258),  # g
    "gPlayerPartyCount":                                          (0x02024029, 0x1),  # g
    "gEnemyParty":                                                (0x0202402C, 0x258),  # g
    "gEnemyPartyCount":                                           (0x0202402A, 0x1),  # g
    "gBattleTypeFlags":                                           (0x02022B4C, 0x4),  # g
    "gBattleMons":                                                (0x02023BE4, 0x160),  # g
    "gBattlersCount":                                             (0x02023BCC, 0x1),  # g
    "gActiveBattler":                                             (0x02023BC4, 0x1),  # g
    "gBattleOutcome":                                             (0x02023E8A, 0x1),  # g
    "gBattleMainFunc":                                            (0x03004F84, 0x4),  # g
    "gBattleControllerExecFlags":                                 (0x02023BC8, 0x4),  # g
    "gDisplayedStringBattle":                                     (0x0202298C, 0x12C),  # g
    "gMain":                                                      (0x030030F0, 0x43C),  # g
    "CB1_Overworld":                                              (0x08056534, 0x42),  # g
    "CB2_Overworld":                                              (0x080565B4, 0x2C),  # l
    "CB2_OverworldBasic":                                         (0x080565A8, 0xA),  # g
    "CB2_LoadMap":                                                (0x0805671C, 0x30),  # g
    "CB2_LoadMap2":                                               (0x0805674C, 0x3C),  # l
    "CB2_NewGame":                                                (0x08056644, 0x60),  # g
    "CB2_ContinueSavedGame":                                      (0x08056938, 0x84),  # g
    "CB2_WhiteOut":                                               (0x080566A4, 0x78),  # g
    "CB2_ReturnToField":                                          (0x080567DC, 0x2C),  # g
    "CB2_ReturnToFieldLocal":                                     (0x08056808, 0x24),  # l
    "CB2_ReturnToFieldWithOpenMenu":                              (0x080568A8, 0x1C),  # g
    "CB2_ReturnToFieldContinueScript":                            (0x080568C4, 0x1C),  # g
    "CB2_ReturnToFieldContinueScriptPlayMapMusic":                (0x080568E0, 0x1C),  # g
    "CB2_InitBattle":                                             (0x0800FD9C, 0x86),  # g
    "CB2_InitBattleInternal":                                     (0x0800FE24, 0x1C8),  # l
    "CB2_HandleStartBattle":                                      (0x08010508, 0x3BC),  # l
    "BattleMainCB2":                                              (0x08011100, 0x74),  # g
    "CB2_ReshowBattleScreenAfterMenu":                            (0x080777E8, 0x2C4),  # l
    "CB2_EndWildBattle":                                          (0x0807FB40, 0x60),  # l
    "CB2_EndScriptedWildBattle":                                  (0x0807FBA0, 0x50),  # l
    "CB2_EndTrainerBattle":                                       (0x080804AC, 0xAC),  # l
    "CB2_EvolutionSceneUpdate":                                   (0x080CE710, 0x1A),  # l
    "CB2_BagMenuRun":                                             (0x08107EE0, 0x1A),  # l
    "CB2_BagMenuFromStartMenu":                                   (0x08107EB8, 0x14),  # g
    "CB2_BagMenuFromBattle":                                      (0x08107ECC, 0x14),  # g
    "CB2_InitPartyMenu":                                          (0x0811EBD0, 0x2A),  # l
    "CB2_UpdatePartyMenu":                                        (0x0811EBA0, 0x1A),  # l
    "CB2_PartyMenuFromStartMenu":                                 (0x08126EB0, 0x2C),  # g
    "CB2_RunPokemonSummaryScreen":                                (0x08137EE8, 0x16),  # l
    "CB2_PokedexScreen":                                          (0x081024D4, 0x38),  # g
    "CB2_OpenPokedexFromStartMenu":                               (0x0810275C, 0x3C),  # g
    "CB2_OptionMenu":                                             (0x08088454, 0xC0),  # l
    "CB2_TrainerCard":                                            (0x08089070, 0x16),  # l
    "CB2_BuyMenu":                                                (0x0809ADE4, 0x1A),  # l
    "CB2_PokeStorage":                                            (0x0808CDC4, 0x1E),  # l
    "CB2_RegionMap":                                              (0x080C08B4, 0x16),  # l
    "CB2_NamingScreen":                                           (0x0809FB70, 0x16),  # l
    "CB2_InitTitleScreen":                                        (0x08078914, 0x220),  # g
    "CB2_TitleScreenRun":                                         (0x08078B9C, 0x16),  # l
    "CB2_InitMainMenu":                                           (0x0800C300, 0xC),  # g
    "CB2_MainMenu":                                               (0x0800C2D4, 0x16),  # l
    "CB2_NewGameScene":                                           (0x0812EB10, 0x1A),  # l
    "CB2_Intro":                                                  (0x080EC9D4, 0x16),  # l
    "sLockFieldControls":                                         (0x03000F9C, 0x1),  # l
    "sGlobalScriptContextStatus":                                 (0x03000EA8, 0x1),  # l
    "sGlobalScriptContext":                                       (0x03000EB0, 0x74),  # l
    "sImmediateScriptContext":                                    (0x03000F28, 0x74),  # l
    "sMessageBoxType":                                            (0x0203709C, 0x1),  # l
    "sMsgBoxIsCancelable":                                        (0x03000F9E, 0x1),  # l
    "gPlayerAvatar":                                              (0x02037078, 0x20),  # g
    "gObjectEvents":                                              (0x02036E38, 0x240),  # g
    "gMapHeader":                                                 (0x02036DFC, 0x1C),  # g
    "gStringVar1":                                                (0x02021CD0, 0x20),  # g
    "gStringVar2":                                                (0x02021CF0, 0x14),  # g
    "gStringVar3":                                                (0x02021D04, 0x14),  # g
    "gStringVar4":                                                (0x02021D18, 0x3E8),  # g
    "sTextPrinters":                                              (0x02020034, 0x480),  # l
    "gTextFlags":                                                 (0x03003E50, 0x4),  # g
    "gPaletteFade":                                               (0x02037AB8, 0x10),  # g
    "gTasks":                                                     (0x03005090, 0x280),  # g
    "Task_BattleTransition":                                      (0x080D0978, 0x38),  # l
    "Task_StartMenuHandleInput":                                  (0x0806F1F0, 0x68),  # g
    "Task_DrawFieldMessageBox":                                   (0x08069370, 0x9C),  # l
    "gSpeciesNames":                                              (0x08245EE0, 0x11B4),  # g
    "gMoveNames":                                                 (0x08247094, 0x1207),  # g
    "gItems":                                                     (0x083DB028, 0x4074),  # g
    "gAbilityNames":                                              (0x0824FC40, 0x3F6),  # g
    "gTypeNames":                                                 (0x0824F1A0, 0x7E),  # g
    "gNatureNamePointers":                                        (0x08463E60, 0x64),  # g
    "sMapNames":                                                  (0x083F1CAC, 0x1B4),  # l
    "gMapGroups":                                                 (0x083526A8, None),  # g
    "gBattlerControllerFuncs":                                    (0x03004FE0, 0x10),  # g
    "gActionSelectionCursor":                                     (0x02023FF8, 0x4),  # g
    "gMoveSelectionCursor":                                       (0x02023FFC, 0x4),  # g
    "gBattleBufferA":                                             (0x02022BC4, 0x800),  # g
    "gBattlescriptCurrInstr":                                     (0x02023D74, 0x4),  # g
    "gBattleCommunication":                                       (0x02023E82, 0x8),  # g
    "HandleInputChooseAction_Player":                             (0x0802E438, 0x206),  # l HandleInputChooseAction
    "HandleInputChooseAction_Safari":                             (0x080DD5A4, 0x184),  # l HandleInputChooseAction
    "HandleInputChooseAction_OakOldMan":                          (0x080E763C, 0x206),  # l HandleInputChooseAction
    "HandleInputChooseAction_Pokedude":                           (0x08156140, 0xA),  # l HandleInputChooseAction
    "HandleInputChooseMove":                                      (0x0802EA10, 0x3CC),  # g
    "OakOldManHandleInputChooseMove":                             (0x080E7988, 0x30),  # g
    "HandleInputChooseTarget":                                    (0x0802E674, 0x39C),  # l
    "Task_BattleStart":                                           (0x0807F620, 0x70),  # l
    "CB2_EndMarowakBattle":                                       (0x0807FBF0, 0x6C),  # l
    "sStartMenuCallback":                                         (0x020370F0, 0x4),  # l
    "sStartMenuCursorPos":                                        (0x020370F4, 0x1),  # l
    "sNumStartMenuItems":                                         (0x020370F5, 0x1),  # l
    "sStartMenuOrder":                                            (0x020370F6, 0x9),  # l
    "StartCB_HandleInput":                                        (0x0806F280, 0x114),  # l
    "task50_startmenu":                                           (0x0806F168, 0x1E),  # l
    "sSaveDialogCB":                                              (0x03000FA4, 0x4),  # l
    "SaveDialogCB_AskSaveHandleInput":                            (0x0806F7F8, 0x72),  # l
    "SaveDialogCB_AskOverwriteOrReplacePreviousFileHandleInput":  (0x0806F8DC, 0x46),  # l
    "sMenu_Menu":                                                 (0x0203ADE4, 0xC),  # l sMenu
    "Task_YesNoMenu_HandleInput":                                 (0x0809CE54, 0x74),  # l
    "Task_MultichoiceMenu_HandleInput":                           (0x0809CC98, 0xB0),  # l
    "Task_MapNamePopup":                                          (0x080981AC, 0x140),  # l
    "WaitForAorBPress":                                           (0x0806B898, 0xA4),  # l
    "IsFieldMessageBoxHidden":                                    (0x0806951C, 0x1A),  # g
    "WaitForMovementFinish":                                      (0x0806B288, 0x28),  # l
    "CB2_InitOptionMenu":                                         (0x0808835C, 0x16),  # l
    "sOptionMenuPtr":                                             (0x02039620, 0x4),  # l
    "Task_OptionMenu":                                            (0x08088780, 0x13E),  # l
    "Task_HandleChooseMonInput":                                  (0x0811FB28, 0x7C),  # g
    "Task_HandleSelectionMenuInput":                              (0x08122C5C, 0xF0),  # l
    "gPartyMenu":                                                 (0x0203B0A0, 0x14),  # g
    "Task_BagMenu_HandleInput":                                   (0x08108F0C, 0x1D0),  # l
    "Task_FieldItemContextMenuHandleInput":                       (0x08109BE4, 0x6C),  # l
    "Task_AnimateWin0v":                                          (0x08108CFC, 0x64),  # l
    "gBagMenuState":                                              (0x0203ACFC, 0x14),  # g
    "sScriptMenuDelay":                                           (0x02039988, 0x1),  # l sDelay
    "gBattleScripting":                                           (0x02023FC4, 0x24),  # g
    "CB2_OptionsMenuFromStartMenu":                               (0x08088388, 0xA8),  # g
    "CB2_DoChangeMap":                                            (0x080C9BFC, 0xEC),  # g
    "Task_ExitDoor":                                              (0x0807DFBC, 0x250),  # l
    "Task_ExitNonAnimDoor":                                       (0x0807E20C, 0xC0),  # l
    "Task_ExitNonDoor":                                           (0x0807E2CC, 0x50),  # l
    "Task_TeleportWarpIn":                                        (0x0807E31C, 0x5C),  # l
    "Task_Teleport2Warp":                                         (0x0807E718, 0x6C),  # l
    "Task_TeleportWarp":                                          (0x0807E784, 0x88),  # l
    "Task_DoorWarp":                                              (0x0807E80C, 0x174),  # l
    "Task_StairWarp":                                             (0x0807E980, 0x144),  # l
    "Task_ExitStairs":                                            (0x0807EC34, 0x86),  # l
    "Task_WaitFadeAndCreateStartMenuTask":                        (0x0807E378, 0x28),  # l
    "Task_SafariZoneRanOutOfBalls":                               (0x0807E3C8, 0x22),  # l
    "Task_ContinueScript":                                        (0x0807DD04, 0x1E),  # l
    "Task_BarnDoorWipe":                                          (0x0807F204, 0xF6),  # g
    "Task_RushInjuredPokemonToCenter":                            (0x0807F45C, 0x194),  # l
    "gSpecialVars":                                               (0x0815FD0C, None),  # g
    "gFieldCallback":                                             (0x03005020, 0x4),  # g
    "FieldCB_SafariZoneRanOutOfBalls":                            (0x0807E3EC, 0x20),  # g
    "sTrainerCardDataPtr":                                        (0x020397A4, 0x4),  # l
    "Task_TrainerCard":                                           (0x080890C0, 0x364),  # l
    "sYesNoWindowId":                                             (0x0203ADF3, 0x1),  # l
    "StartCB_Save1":                                              (0x0806F5A4, 0x24),  # l
    "StartCB_Save2":                                              (0x0806F5C8, 0x5A),  # l
    "StartMenuSaveCallback":                                      (0x0806F4E8, 0x14),  # l
    "StartMenuPokemonCallback":                                   (0x0806F44C, 0x34),  # l
    "StartMenuBagCallback":                                       (0x0806F480, 0x34),  # l
    "StartMenuPlayerCallback":                                    (0x0806F4B4, 0x34),  # l
    "StartMenuOptionCallback":                                    (0x0806F4FC, 0x44),  # l
    "StartMenuExitCallback":                                      (0x0806F540, 0x14),  # l
    "CB2_OpenBagMenu":                                            (0x08107F10, 0x2A),  # l
    "CB2_InitTrainerCard":                                        (0x080895B8, 0x18A),  # l
    "Task_ClosePartyMenuAndSetCB2":                               (0x0811FAB4, 0x56),  # l
    "Task_ItemMenu_WaitFadeAndSwitchToExitCallback":              (0x08108B8C, 0x82),  # l
    "HandleMoveSwitching":                                        (0x0802EF58, 0x6B8),  # l
    "SaveDialogCB_PrintAskSaveText":                              (0x0806F7A8, 0x34),  # l
    "sMonSummaryScreen":                                          (0x0203B140, 0x4),  # l
    "Task_InputHandler_Info":                                     (0x08134840, 0x36C),  # l
    "Task_PokeSum_FlipPages":                                     (0x08134BAC, 0x2D6),  # l
    "Task_PokeSum_SwitchDisplayedPokemon":                        (0x0813B3F0, 0x35E),  # l
    "Task_HandleInput_SelectMove":                                (0x08138CD8, 0x3D8),  # l
    "Task_FlipPages_FromInfo":                                    (0x08134E84, 0x31C),  # l
    "CB2_ShowPokemonSummaryScreen":                               (0x08122D78, 0x44),  # l
    "CB2_SetUpPSS":                                               (0x08135C34, 0x2EC),  # l
    "CB2_ReturnToPartyMenuFromSummaryScreen":                     (0x08122DBC, 0x44),  # l
    "gMultiUsePlayerCursor":                                      (0x03004FF4, 0x1),  # g
    "sSpecialFlags":                                              (0x020370E0, 0x10),  # g
    "gSpecialVar_Result":                                         (0x020370D0, 0x2),  # g
    "VMap":                                                       (0x03005040, 0xC),  # g
    "gSpeciesInfo":                                               (0x08254784, 0x2D10),  # g
    "gBattleMoves":                                               (0x08250C04, 0x10A4),  # g
    "gBattlerPartyIndexes":                                       (0x02023BCE, 0x8),  # g
    "gBattlerPositions":                                          (0x02023BD6, 0x4),  # g
    "gAbsentBattlerFlags":                                        (0x02023D70, 0x1),  # g
    "gExperienceTables":                                          (0x08253AE4, 0xCA0),  # g
    "ListMenuDummyTask":                                          (0x08106ECC, 0x2),  # l
    "sMessageWindowId":                                           (0x020399D0, 0x1),  # l
    "Task_ContinueTaskAfterMessagePrints":                        (0x080BF534, 0x2C),  # l
    "Task_CallYesOrNoCallback":                                   (0x080BF560, 0x70),  # l
    "sMultichoiceLists":                                          (0x083E04B0, 0x208),  # l
    "sPartyMenuInternal":                                         (0x0203B09C, 0x4),  # l
    "sCursorOptions":                                             (0x0845A618, 0xF0),  # l
    "Task_InputHandler_SelectOrForgetMove":                       (0x081393D4, 0x394),  # l
    "sMoveSelectionCursorPos":                                    (0x0203B16D, 0x1),  # l
    "sBagMenuDisplay":                                            (0x0203AD10, 0x4),  # l
    "sPocketNames":                                               (0x08452CFC, 0xC),  # l
    "sContextMenuItemsPtr":                                       (0x0203AD24, 0x4),  # l
    "sContextMenuNumItems":                                       (0x0203AD28, 0x1),  # l
    "sItemMenuContextActions":                                    (0x08452EB8, 0x60),  # l
    "gSpecialVar_ItemId":                                         (0x0203AD30, 0x2),  # g
    "Task_MoveItemInPocket_HandleInput":                          (0x081094B0, 0xFC),  # l
    "Task_SelectQuantityToToss":                                  (0x08109DEC, 0xBC),  # l
    "Task_SelectQuantityToSell":                                  (0x0810A85C, 0xE4),  # l
    "Task_WaitPressAB_AfterSell":                                 (0x0810AAF4, 0x4C),  # l
    "sShopData":                                                  (0x02039934, 0x1C),  # l
    "sShopMenuActions_BuySellQuit":                               (0x083DF09C, 0x18),  # l
    "Task_ShopMenu":                                              (0x0809AC10, 0x4C),  # l
    "Task_BuyMenu":                                               (0x0809BBC0, 0xE0),  # l
    "Task_BuyHowManyDialogueHandleInput":                         (0x0809BD8C, 0x102),  # l
    "Task_ReturnToItemListAfterItemPurchase":                     (0x0809BF68, 0x30),  # l
    "gText_Var1CertainlyHowMany":                                 (0x08416766, 0x28),  # g
    "gText_HereYouGoThankYou":                                    (0x084167E7, 0x19),  # g
    "sNamingScreen":                                              (0x0203998C, 0x4),  # l
    "Task_NamingScreen":                                          (0x0809DD88, 0x96),  # l
    "Task_HandleInput":                                           (0x0809F26C, 0x30),  # l
    "Task_UpdateButtonFlash":                                     (0x0809E58C, 0xB8),  # l
    "sKeyboardChars":                                             (0x083E22D0, 0x60),  # l
    "sPageColumnCounts":                                          (0x083E2330, 0x3),  # l
    "gSprites":                                                   (0x0202063C, 0x1144),  # g
    "gText_HowManyWouldYouLikeToSell":                            (0x08416911, 0x25),  # g
    "gText_TurnedOverItemsWorthYen":                              (0x08416959, 0x21),  # g
    "gText_TossOutHowManyStrVar1s":                               (0x084163DB, 0x19),  # g
    "gText_ThrowAwayStrVar2OfThisItemQM":                         (0x08416409, 0x1C),  # g
    "sPokedexScreenData":                                         (0x0203ACF0, 0x4),  # l
    "Task_DexScreen_RegisterMonToPokedex":                        (0x08106BE8, 0x290),  # l
    "gBattleResources":                                           (0x02023FF4, 0x4),  # g
    "gBattleStruct":                                              (0x02023FE8, 0x4),  # g
    "CB2_InitBuyMenu":                                            (0x0809AE14, 0x158),  # l
    "CB2_GoToSellMenu":                                           (0x0809ACD4, 0x24),  # l
    "Task_ItemContextMenuByLocation":                             (0x081090DC, 0x30),  # l
    "Task_ItemContext_FieldOrBattle":                             (0x08109BB8, 0x2C),  # l
    "Task_AnimateSwitchPockets":                                  (0x08109298, 0x120),  # l
    "Task_SellItem_Yes":                                          (0x0810A940, 0x94),  # l
    "Task_FinalizeSaleToShop":                                    (0x0810A9D4, 0x120),  # l
    "Task_TossItem_Yes":                                          (0x08109EA8, 0x9C),  # l
    "Task_ItemMenuAction_BattleUse":                              (0x0810A324, 0x4C),  # l
    "Task_TossItem_No":                                           (0x08109DB0, 0x3C),  # l
    "Task_SellItem_No":                                           (0x0810A720, 0x50),  # l
    "Task_ConfirmTossItems":                                      (0x08109D38, 0x78),  # l
    "Task_ItemMenuAction_Toss":                                   (0x08109CC0, 0x78),  # l
    "Task_ItemMenuAction_Cancel":                                 (0x0810A2DC, 0x48),  # l
    "Task_ReturnToBagFromContextMenu":                            (0x0810A1F8, 0x90),  # g
    "Task_RedrawArrowsAndReturnToBagMenuSelect":                  (0x0810910C, 0x34),  # l
    "Task_PrintSaleConfirmationText":                             (0x0810A690, 0x7C),  # l
    "Task_ShowSellYesNoMenu":                                     (0x0810A70C, 0x14),  # l
    "Task_InitSaleQuantitySelectInterface":                       (0x0810A770, 0xC4),  # l
    "Task_ItemContext_Sell":                                      (0x0810A568, 0xEC),  # l
    "Task_WaitAB_RedrawAndReturnToBag":                           (0x08109F44, 0xBC),  # l
    "gText_ThrewAwayStrVar2StrVar1s":                             (0x084163F4, 0x15),  # g
    "Task_PokedexScreen":                                         (0x0810287C, 0x3AC),  # l
    "Task_DexScreen_NumericalOrder":                              (0x08102F80, 0x1FC),  # l
    "Task_DexScreen_CharacteristicOrder":                         (0x08103238, 0x224),  # l
    "Task_DexScreen_CategorySubmenu":                             (0x08103AC8, 0x76C),  # l
    "Task_DexScreen_ShowMonPage":                                 (0x081042EC, 0x378),  # l
    "CB2_ClosePokedex":                                           (0x08102858, 0x24),  # g
    "CB2_LoadNamingScreen":                                       (0x0809D9E0, 0xA4),  # l
    "ChangePokemonNickname_CB":                                   (0x080CC144, 0x2C),  # l
    "gMapConnectionFlags":                                        (0x02036E24, 0x4),  # l
    "gMonIconTable":                                              (0x083D37A0, 0x6E0),  # g
    "gMonIconPaletteIndices":                                     (0x083D3E80, 0x1B8),  # g
    "gMonIconPalettes":                                           (0x083D3740, 0x60),  # g
    "gSpecialVar_LastTalked":                                     (0x020370D2, 0x2),  # g
    "gSelectedObjectEvent":                                       (0x03005074, 0x1),  # g
    "gQuestLogState":                                             (0x0203ADFA, 0x1),  # g
    "sMsgIsSignpost":                                             (0x03000FA1, 0x1),  # l
    "gText_WontHaveEffect":                                       (0x084169DC, 0x1C),  # g
    "gText_CantBeUsedOnPkmn":                                     (0x084169F8, 0x26),  # g
    "gText_CantUseUntilNewBadge":                                 (0x08416AE2, 0x34),  # g
    "Task_PrintAndWaitForText":                                   (0x08120328, 0x48),  # l
    "Task_RunTrainerSeeFuncList":                                 (0x08081EDC, 0x58),  # l
    "Task_RevealTrainer_RunTrainerSeeFuncList":                   (0x0808243C, 0xAE),  # l
    "Task_EvolutionScene":                                        (0x080CE8DC, 0xC60),  # l
    "gBattlePartyCurrentOrder":                                   (0x0203B0DC, 0x3),  # g
    "gChosenActionByBattler":                                     (0x02023D7C, 0x4),  # g
    "gText_MoveToWhere":                                          (0x084171F1, 0xF),  # g
}
