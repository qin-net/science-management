import 'package:flutter/material.dart';

const _seed = Color(0xFF235789);

const _lightSurface = Color(0xFFFFFEFA);
const _lightCanvas = Color(0xFFF3F2ED);
const _darkSurface = Color(0xFF1D1F1B);
const _darkCanvas = Color(0xFF151614);

ColorScheme _paperScheme(Brightness brightness) {
  final dark = brightness == Brightness.dark;
  final base = ColorScheme.fromSeed(seedColor: _seed, brightness: brightness);
  return base.copyWith(
    primary: dark ? const Color(0xFF8CB4D8) : _seed,
    onPrimary: dark ? const Color(0xFF102A3D) : Colors.white,
    primaryContainer: dark ? const Color(0xFF27445C) : const Color(0xFFDCE7F1),
    onPrimaryContainer: dark ? const Color(0xFFD6E6F4) : const Color(0xFF173F5F),
    secondaryContainer: dark ? const Color(0xFF2C3430) : const Color(0xFFE6ECE6),
    onSecondaryContainer: dark ? const Color(0xFFD3DCD4) : const Color(0xFF26352A),
    tertiaryContainer: dark ? const Color(0xFF3A3526) : const Color(0xFFF2E8CF),
    onTertiaryContainer: dark ? const Color(0xFFE9DFC6) : const Color(0xFF4A3A12),
    surface: dark ? _darkSurface : _lightSurface,
    onSurface: dark ? const Color(0xFFE9E8E1) : const Color(0xFF1B1E1A),
    surfaceContainerLowest: dark ? _darkCanvas : _lightSurface,
    surfaceContainerLow: dark ? const Color(0xFF1A1B18) : const Color(0xFFF7F6F1),
    surfaceContainer: dark ? const Color(0xFF22241F) : const Color(0xFFF1F0EA),
    surfaceContainerHigh: dark ? const Color(0xFF292B25) : const Color(0xFFEAE9E3),
    surfaceContainerHighest: dark ? const Color(0xFF30322B) : const Color(0xFFE3E2DA),
    onSurfaceVariant: dark ? const Color(0xFF9B9D92) : const Color(0xFF64675E),
    outline: dark ? const Color(0xFF5D6258) : const Color(0xFFB9B8AE),
    outlineVariant: dark ? const Color(0xFF3A3D35) : const Color(0xFFD2D1C8),
    error: dark ? const Color(0xFFD98A82) : const Color(0xFF9D4038),
    errorContainer: dark ? const Color(0xFF4A2420) : const Color(0xFFF4DAD6),
    onErrorContainer: dark ? const Color(0xFFFFDAD4) : const Color(0xFF4A1510),
    inverseSurface: dark ? const Color(0xFFE9E8E1) : const Color(0xFF2B2E28),
    onInverseSurface: dark ? const Color(0xFF1B1E1A) : const Color(0xFFF5F4EE),
    surfaceTint: Colors.transparent,
    shadow: Colors.transparent,
  );
}

ThemeData buildAppTheme(Brightness brightness) {
  final scheme = _paperScheme(brightness);
  return ThemeData(
    useMaterial3: true,
    brightness: brightness,
    colorScheme: scheme,
    scaffoldBackgroundColor: brightness == Brightness.light
        ? _lightCanvas
        : _darkCanvas,
    canvasColor: scheme.surface,
    visualDensity: VisualDensity.standard,
    appBarTheme: AppBarTheme(
      centerTitle: false,
      elevation: 0,
      scrolledUnderElevation: 0,
      backgroundColor: scheme.surface,
      surfaceTintColor: Colors.transparent,
      foregroundColor: scheme.onSurface,
      titleSpacing: 20,
      toolbarHeight: 68,
      titleTextStyle: TextStyle(
        fontSize: 20,
        fontWeight: FontWeight.w800,
        letterSpacing: -0.2,
        color: scheme.onSurface,
      ),
    ),
    cardTheme: CardThemeData(
      elevation: 0,
      color: scheme.surface,
      surfaceTintColor: Colors.transparent,
      clipBehavior: Clip.antiAlias,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: scheme.outlineVariant.withValues(alpha: 0.7)),
      ),
      margin: EdgeInsets.zero,
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: scheme.surfaceContainerLow,
      hintStyle: TextStyle(color: scheme.onSurfaceVariant),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: BorderSide.none,
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: BorderSide.none,
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: BorderSide(color: scheme.primary, width: 1.5),
      ),
      errorBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: BorderSide(color: scheme.error),
      ),
      focusedErrorBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: BorderSide(color: scheme.error, width: 1.5),
      ),
      contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 15),
    ),
    navigationBarTheme: NavigationBarThemeData(
      height: 72,
      elevation: 0,
      backgroundColor: scheme.surface,
      surfaceTintColor: Colors.transparent,
      indicatorColor: scheme.primaryContainer,
      indicatorShape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(999),
      ),
      labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
      labelTextStyle: WidgetStateProperty.resolveWith((states) {
        final selected = states.contains(WidgetState.selected);
        return TextStyle(
          fontSize: 12,
          fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
          color: selected ? scheme.primary : scheme.onSurfaceVariant,
        );
      }),
      iconTheme: WidgetStateProperty.resolveWith((states) {
        final selected = states.contains(WidgetState.selected);
        return IconThemeData(
          size: 24,
          color: selected ? scheme.onPrimaryContainer : scheme.onSurfaceVariant,
        );
      }),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        minimumSize: const Size(0, 46),
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 12),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
        textStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(0, 46),
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 12),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
        side: BorderSide(color: scheme.outlineVariant),
        textStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(
        minimumSize: const Size(0, 44),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
        textStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
      ),
    ),
    listTileTheme: ListTileThemeData(
      contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      iconColor: scheme.onSurfaceVariant,
    ),
    dialogTheme: DialogThemeData(
      backgroundColor: scheme.surface,
      surfaceTintColor: Colors.transparent,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
    ),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      backgroundColor: scheme.inverseSurface,
      contentTextStyle: TextStyle(color: scheme.onInverseSurface, fontSize: 13),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
    ),
    bottomSheetTheme: BottomSheetThemeData(
      backgroundColor: scheme.surface,
      surfaceTintColor: Colors.transparent,
      showDragHandle: true,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
    ),
    progressIndicatorTheme: ProgressIndicatorThemeData(
      color: scheme.primary,
      linearTrackColor: scheme.surfaceContainerHighest,
    ),
    tooltipTheme: TooltipThemeData(
      decoration: BoxDecoration(
        color: scheme.inverseSurface,
        borderRadius: BorderRadius.circular(8),
      ),
      textStyle: TextStyle(color: scheme.onInverseSurface, fontSize: 12),
    ),
    chipTheme: ChipThemeData(
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(999)),
      side: BorderSide(color: scheme.outlineVariant),
      labelStyle: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      selectedColor: scheme.primaryContainer,
      checkmarkColor: scheme.onPrimaryContainer,
    ),
    dividerTheme: DividerThemeData(
      color: scheme.outlineVariant.withValues(alpha: 0.6),
      thickness: 1,
    ),
  );
}
